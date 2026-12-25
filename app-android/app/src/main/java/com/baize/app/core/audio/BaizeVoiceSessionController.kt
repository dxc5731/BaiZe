package com.baize.app.core.audio

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import androidx.core.content.ContextCompat
import com.baize.app.core.network.ApiClient
import com.baize.app.data.model.SpeakerMatchDto
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.ArrayDeque
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.max
import kotlin.math.sqrt

enum class VoiceSessionState {
    NO_PERMISSION,
    IDLE,
    LISTENING,
    THINKING,
    SPEAKING,
    PAUSED,
    ENGINE_UNAVAILABLE
}

data class VoiceUtteranceResult(
    val text: String,
    val emotion: String? = null,
    val durationMs: Int = 0,
    val speaker: SpeakerMatchDto? = null
)

data class VoiceSessionSnapshot(
    val state: VoiceSessionState = VoiceSessionState.IDLE,
    val rmsLevel: Float = 0.08f,
    val partialTranscript: String = "",
    val statusHint: String = "轻点开始语音聊天",
    val handsFreeEnabled: Boolean = true,
    val isCapturingSpeech: Boolean = false,
    val lastSpeaker: SpeakerMatchDto? = null
)

/**
 * 伴聊页无输入框纯语音会话控制器（原生 AudioRecord + 自适应能量 VAD + 后端中文 ASR + 声纹核验）：
 * - 彻底脱离手机厂商/谷歌 SpeechRecognizer，100% 兼容国行鸿蒙/澎湃/ColorOS/OriginOS/MagicOS 且零开麦提示音；
 * - 16kHz 单声道 16-bit PCM 实时采音，内置 440ms 前置环形缓冲不吞首字，停顿 1s 自动封装 WAV 上传后端识别；
 * - 内置短句会话粘性保护（<1.1s 如“嗯/好的”沿用已确认说话人身份，不误踢主人）；
 * - 白泽思考与 TTS 播报期间严格停麦防回声，播完延迟 420ms 自动恢复倾听；
 * - 说话中轻点声纹球可立即结束收音并发送，播报中轻点可随时打断重听。
 */
class BaizeVoiceSessionController(
    context: Context,
    private val onUtteranceFinalized: (VoiceUtteranceResult) -> Unit
) {
    private val appContext = context.applicationContext
    private val mainHandler = Handler(Looper.getMainLooper())
    private val ioScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private val _snapshot = MutableStateFlow(VoiceSessionSnapshot())
    val snapshot: StateFlow<VoiceSessionSnapshot> = _snapshot

    private var listenJob: Job? = null
    private var restartJob: Job? = null
    private val forceCommitFlag = AtomicBoolean(false)
    @Volatile
    private var stickySpeaker: SpeakerMatchDto? = null

    fun clearSpeakerState() {
        stickySpeaker = null
        _snapshot.value = _snapshot.value.copy(lastSpeaker = null)
    }

    @Volatile
    private var released = false

    @Volatile
    private var foregroundActive = true

    fun hasMicPermission(): Boolean {
        return ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
    }

    fun syncPermissionAndAutoStart(autoStartIfGranted: Boolean = true) {
        if (released) return
        if (!hasMicPermission()) {
            stopCaptureInternal()
            _snapshot.value = _snapshot.value.copy(
                state = VoiceSessionState.NO_PERMISSION,
                rmsLevel = 0.06f,
                partialTranscript = "",
                isCapturingSpeech = false,
                statusHint = "开启麦克风后即可直接和白泽语音聊天"
            )
            return
        }
        if (autoStartIfGranted && foregroundActive && _snapshot.value.handsFreeEnabled) {
            val cur = _snapshot.value.state
            if (cur == VoiceSessionState.NO_PERMISSION || cur == VoiceSessionState.IDLE || cur == VoiceSessionState.ENGINE_UNAVAILABLE) {
                startListeningInternal()
            }
        } else if (_snapshot.value.state == VoiceSessionState.NO_PERMISSION) {
            _snapshot.value = _snapshot.value.copy(
                state = VoiceSessionState.IDLE,
                isCapturingSpeech = false,
                statusHint = "轻点声纹球，直接和白泽聊天"
            )
        }
    }

    fun startListening() {
        if (released || !foregroundActive) return
        if (!hasMicPermission()) {
            _snapshot.value = _snapshot.value.copy(
                state = VoiceSessionState.NO_PERMISSION,
                isCapturingSpeech = false,
                statusHint = "需要麦克风权限才能和白泽语音聊天"
            )
            return
        }
        _snapshot.value = _snapshot.value.copy(handsFreeEnabled = true)
        startListeningInternal()
    }

    /** 若用户已开始说话则立即结束收音并识别；尚未说话则暂停收音 */
    fun finishSpeechOrPause() {
        val snap = _snapshot.value
        if (snap.state == VoiceSessionState.LISTENING && snap.isCapturingSpeech) {
            forceCommitFlag.set(true)
        } else {
            pauseListening()
        }
    }

    fun pauseListening(hint: String = "已暂停收音 · 轻点声纹球继续") {
        stopCaptureInternal()
        _snapshot.value = _snapshot.value.copy(
            state = VoiceSessionState.PAUSED,
            rmsLevel = 0.06f,
            partialTranscript = "",
            isCapturingSpeech = false,
            statusHint = hint,
            handsFreeEnabled = false
        )
    }

    fun onAiThinkingStarted() {
        stopCaptureInternal()
        _snapshot.value = _snapshot.value.copy(
            state = VoiceSessionState.THINKING,
            rmsLevel = 0.12f,
            isCapturingSpeech = false,
            statusHint = "白泽正在思索回应…"
        )
    }

    fun onAiSpeakingStarted() {
        stopCaptureInternal()
        _snapshot.value = _snapshot.value.copy(
            state = VoiceSessionState.SPEAKING,
            rmsLevel = 0.14f,
            partialTranscript = "",
            isCapturingSpeech = false,
            statusHint = "白泽回应中 · 轻点可打断"
        )
    }

    fun onAiTurnCompleted() {
        if (released) return
        val snap = _snapshot.value
        if (snap.state == VoiceSessionState.PAUSED || snap.state == VoiceSessionState.NO_PERMISSION) {
            return
        }
        if (foregroundActive && snap.handsFreeEnabled && hasMicPermission()) {
            _snapshot.value = snap.copy(
                state = VoiceSessionState.IDLE,
                rmsLevel = 0.08f,
                partialTranscript = "",
                isCapturingSpeech = false,
                statusHint = "白泽正竖起耳朵等你开口…"
            )
            scheduleRestart(delayMs = 420L)
        } else {
            _snapshot.value = snap.copy(
                state = VoiceSessionState.IDLE,
                rmsLevel = 0.08f,
                partialTranscript = "",
                isCapturingSpeech = false,
                statusHint = "轻点声纹球继续和白泽聊天"
            )
        }
    }

    fun onForegroundChanged(isForeground: Boolean) {
        foregroundActive = isForeground
        if (!isForeground) {
            stopCaptureInternal()
            if (_snapshot.value.state == VoiceSessionState.LISTENING) {
                _snapshot.value = _snapshot.value.copy(
                    state = VoiceSessionState.IDLE,
                    rmsLevel = 0.06f,
                    partialTranscript = "",
                    isCapturingSpeech = false,
                    statusHint = "轻点声纹球继续和白泽聊天"
                )
            }
        } else if (!released && _snapshot.value.handsFreeEnabled && hasMicPermission()) {
            if (_snapshot.value.state == VoiceSessionState.IDLE) {
                scheduleRestart(delayMs = 350L)
            }
        }
    }

    fun release() {
        released = true
        foregroundActive = false
        stopCaptureInternal()
        ioScope.cancel()
    }

    private fun scheduleRestart(delayMs: Long) {
        restartJob?.cancel()
        restartJob = ioScope.launch {
            delay(delayMs)
            if (!released && foregroundActive && _snapshot.value.handsFreeEnabled && hasMicPermission()) {
                val cur = _snapshot.value.state
                if (cur == VoiceSessionState.IDLE || cur == VoiceSessionState.LISTENING) {
                    startListeningInternal()
                }
            }
        }
    }

    private fun stopCaptureInternal() {
        restartJob?.cancel()
        restartJob = null
        listenJob?.cancel()
        listenJob = null
        forceCommitFlag.set(false)
    }

    @SuppressLint("MissingPermission")
    private fun startListeningInternal() {
        if (released || !foregroundActive || !hasMicPermission()) return
        stopCaptureInternal()
        mainHandler.post { BaizeTtsManager.stop() }

        listenJob = ioScope.launch {
            val sampleRate = 16000
            val frameSamples = 320 // 20ms @ 16kHz
            val minBuf = AudioRecord.getMinBufferSize(
                sampleRate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT
            ).coerceAtLeast(frameSamples * 8)

            val recorder = createBestAudioRecord(sampleRate, minBuf)
            if (recorder == null) {
                _snapshot.value = _snapshot.value.copy(
                    state = VoiceSessionState.ENGINE_UNAVAILABLE,
                    rmsLevel = 0.06f,
                    isCapturingSpeech = false,
                    statusHint = "麦克风暂时被占用，轻点声纹球重试"
                )
                return@launch
            }

            _snapshot.value = _snapshot.value.copy(
                state = VoiceSessionState.LISTENING,
                rmsLevel = 0.12f,
                partialTranscript = "",
                isCapturingSpeech = false,
                statusHint = "正在倾听，直接开口说话就好…"
            )

            var wavToUpload: ByteArray? = null

            try {
                recorder.startRecording()
                val shortBuf = ShortArray(frameSamples)
                val preRoll = ArrayDeque<ByteArray>(24)
                val speechOut = ByteArrayOutputStream(sampleRate * 4)

                var noiseFloor = 360f
                var calibrationFrames = 0
                var calibrationSum = 0f

                var speechDetected = false
                var consecutiveLoudFrames = 0
                var speechMs = 0L
                var silenceMs = 0L
                var idleWaitMs = 0L
                var uiEmitCounter = 0

                while (isActive && !released && foregroundActive) {
                    val read = recorder.read(shortBuf, 0, frameSamples)
                    if (read <= 0) {
                        delay(15)
                        continue
                    }

                    // 计算当前 20ms 帧 RMS 能量
                    var sumSq = 0.0
                    for (i in 0 until read) {
                        val s = shortBuf[i].toDouble()
                        sumSq += s * s
                    }
                    val rms = sqrt(sumSq / read).toFloat()
                    val frameBytes = shortsToLittleEndianBytes(shortBuf, read)

                    // 前 280ms 标定环境底噪
                    if (calibrationFrames < 14) {
                        calibrationSum += rms
                        calibrationFrames += 1
                        if (calibrationFrames == 14) {
                            noiseFloor = (calibrationSum / 14f).coerceIn(160f, 1450f)
                        }
                        if (preRoll.size >= 22) preRoll.removeFirst()
                        preRoll.addLast(frameBytes)
                        continue
                    }

                    val startThreshold = max(noiseFloor * 2.45f, 520f)
                    val endThreshold = max(noiseFloor * 1.55f, 340f)
                    val normLevel = (sqrt((rms / 4200f).coerceAtLeast(0f))).coerceIn(0.08f, 1.0f)

                    uiEmitCounter += 1
                    if (uiEmitCounter % 2 == 0) {
                        _snapshot.value = _snapshot.value.copy(rmsLevel = normLevel)
                    }

                    if (!speechDetected) {
                        idleWaitMs += 20L
                        if (preRoll.size >= 22) preRoll.removeFirst()
                        preRoll.addLast(frameBytes)

                        if (rms >= startThreshold) {
                            consecutiveLoudFrames += 1
                            if (consecutiveLoudFrames >= 3) {
                                speechDetected = true
                                silenceMs = 0L
                                speechMs = 0L
                                while (preRoll.isNotEmpty()) {
                                    speechOut.write(preRoll.removeFirst())
                                    speechMs += 20L
                                }
                                _snapshot.value = _snapshot.value.copy(
                                    isCapturingSpeech = true,
                                    statusHint = "白泽正在认真听你说…（轻点可立即发送）"
                                )
                            }
                        } else {
                            consecutiveLoudFrames = 0
                            // 平滑慢速跟踪环境底噪变化
                            noiseFloor = (noiseFloor * 0.985f + rms * 0.015f).coerceIn(150f, 1450f)
                        }

                        // 连续静默 45 秒自动进入待命态省电
                        if (idleWaitMs >= 45_000L) {
                            _snapshot.value = _snapshot.value.copy(
                                state = VoiceSessionState.IDLE,
                                rmsLevel = 0.08f,
                                isCapturingSpeech = false,
                                statusHint = "静待片刻 · 轻点声纹球继续开口聊天"
                            )
                            return@launch
                        }
                    } else {
                        speechOut.write(frameBytes)
                        speechMs += 20L
                        if (rms < endThreshold) {
                            silenceMs += 20L
                        } else {
                            silenceMs = 0L
                        }

                        val manualCommit = forceCommitFlag.getAndSet(false)
                        val reachedSilenceEnd = silenceMs >= 1000L && speechMs >= 360L
                        val reachedMaxLen = speechMs >= 18_000L

                        if (manualCommit || reachedSilenceEnd || reachedMaxLen) {
                            wavToUpload = encodePcm16ToWav(speechOut.toByteArray(), sampleRate)
                            break
                        }
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Throwable) {
                _snapshot.value = _snapshot.value.copy(
                    state = VoiceSessionState.IDLE,
                    rmsLevel = 0.08f,
                    isCapturingSpeech = false,
                    statusHint = "收音中断 · 轻点声纹球重试"
                )
                return@launch
            } finally {
                runCatching { recorder.stop() }
                runCatching { recorder.release() }
            }

            val wavBytes = wavToUpload ?: return@launch
            if (released || !foregroundActive) return@launch

            _snapshot.value = _snapshot.value.copy(
                state = VoiceSessionState.THINKING,
                rmsLevel = 0.12f,
                isCapturingSpeech = false,
                statusHint = "正在听清你的话…"
            )

            // 上传至后端 POST /api/v1/asr/transcribe 识别中文文字 + 语音情绪 + 声纹说话人核验
            try {
                val reqBody = wavBytes.toRequestBody("audio/wav".toMediaType())
                val part = MultipartBody.Part.createFormData("file", "utterance.wav", reqBody)
                val langBody = "zh".toRequestBody("text/plain".toMediaType())
                val resp = ApiClient.api.transcribeAudio(part, langBody)
                val data = resp.data
                val recognized = data?.text?.trim().orEmpty()
                val resolvedSpeaker = resolveSpeakerWithStickiness(data?.speaker)

                if (released || !foregroundActive) return@launch

                if (recognized.isNotEmpty()) {
                    _snapshot.value = _snapshot.value.copy(
                        state = VoiceSessionState.THINKING,
                        partialTranscript = recognized,
                        statusHint = when (resolvedSpeaker?.role) {
                            "guest" -> "已识别为访客，正在以隐私隔离模式回应…"
                            "uncertain" -> "声音略微模糊，白泽先轻声确认一下…"
                            else -> "白泽正在思索回应…"
                        },
                        lastSpeaker = resolvedSpeaker
                    )
                    val utterance = VoiceUtteranceResult(
                        text = recognized,
                        emotion = data?.emotion,
                        durationMs = data?.durationMs ?: 0,
                        speaker = resolvedSpeaker
                    )
                    mainHandler.post {
                        if (!released) onUtteranceFinalized(utterance)
                    }
                } else {
                    // 未识别到有效人声（如短暂杂音），静默续听
                    if (_snapshot.value.handsFreeEnabled) {
                        scheduleRestart(delayMs = 240L)
                    } else {
                        _snapshot.value = _snapshot.value.copy(
                            state = VoiceSessionState.IDLE,
                            statusHint = "未听清声音 · 轻点声纹球再试一次"
                        )
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: IOException) {
                _snapshot.value = _snapshot.value.copy(
                    state = VoiceSessionState.IDLE,
                    rmsLevel = 0.08f,
                    partialTranscript = "",
                    isCapturingSpeech = false,
                    statusHint = "语音识别连接失败，请检查后端地址后轻点重试"
                )
            } catch (e: Throwable) {
                _snapshot.value = _snapshot.value.copy(
                    state = VoiceSessionState.IDLE,
                    rmsLevel = 0.08f,
                    partialTranscript = "",
                    isCapturingSpeech = false,
                    statusHint = "语音识别暂未就绪（${e.message?.take(18) ?: "轻点重试"}）"
                )
            }
        }
    }

    private fun resolveSpeakerWithStickiness(raw: SpeakerMatchDto?): SpeakerMatchDto? {
        if (raw == null) return stickySpeaker
        return when (raw.role) {
            "owner", "uncertain", "guest" -> {
                stickySpeaker = raw
                raw
            }
            "too_short" -> {
                // 短句（<1.1s 如“嗯”“好的”）沿用本会话上一次已确认的说话人，不误踢主人
                stickySpeaker?.copy(reason = raw.reason.ifBlank { "短句沿用当前对话身份" }) ?: raw
            }
            "unenrolled", "disabled" -> {
                stickySpeaker = null
                raw
            }
            else -> stickySpeaker ?: raw
        }
    }

    companion object {
        /**
         * 供声纹注册/当场试测弹窗复用的 16kHz 单声道 WAV 同步采音工具（与伴聊识别 100% 同源同采样率）。
         * 在 IO 线程调用，支持实时 RMS 回调与外部提前停止标记。
         */
        @SuppressLint("MissingPermission")
        suspend fun recordSingleWavClip(
            maxDurationMs: Long = 6_000L,
            stopSignal: AtomicBoolean,
            onRmsLevel: (Float) -> Unit = {},
            onElapsedMs: (Long) -> Unit = {}
        ): ByteArray? {
            val sampleRate = 16000
            val frameSamples = 320 // 20ms
            val minBuf = AudioRecord.getMinBufferSize(
                sampleRate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT
            ).coerceAtLeast(frameSamples * 8)

            val sources = listOf(MediaRecorder.AudioSource.VOICE_RECOGNITION, MediaRecorder.AudioSource.MIC)
            var recorder: AudioRecord? = null
            for (src in sources) {
                val cand = runCatching {
                    AudioRecord(src, sampleRate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, minBuf)
                }.getOrNull()
                if (cand != null && cand.state == AudioRecord.STATE_INITIALIZED) {
                    recorder = cand
                    break
                }
                runCatching { cand?.release() }
            }
            val activeRec = recorder ?: return null
            val out = ByteArrayOutputStream(sampleRate * 4)
            return try {
                activeRec.startRecording()
                val shortBuf = ShortArray(frameSamples)
                var elapsed = 0L
                var tick = 0
                while (!stopSignal.get() && elapsed < maxDurationMs) {
                    val read = activeRec.read(shortBuf, 0, frameSamples)
                    if (read <= 0) {
                        delay(15)
                        continue
                    }
                    var sumSq = 0.0
                    val frameBytes = ByteArray(read * 2)
                    for (i in 0 until read) {
                        val s = shortBuf[i].toInt()
                        sumSq += s.toDouble() * s.toDouble()
                        frameBytes[i * 2] = (s and 0xFF).toByte()
                        frameBytes[i * 2 + 1] = ((s ushr 8) and 0xFF).toByte()
                    }
                    out.write(frameBytes)
                    elapsed += (read * 1000L) / sampleRate
                    tick += 1
                    if (tick % 2 == 0) {
                        val rms = sqrt(sumSq / read).toFloat()
                        val norm = (sqrt((rms / 4200f).coerceAtLeast(0f))).coerceIn(0.08f, 1.0f)
                        onRmsLevel(norm)
                        onElapsedMs(elapsed)
                    }
                }
                val pcm = out.toByteArray()
                if (pcm.size < sampleRate) null else buildWavBytes(pcm, sampleRate)
            } finally {
                runCatching { activeRec.stop() }
                runCatching { activeRec.release() }
            }
        }

        private fun buildWavBytes(pcmData: ByteArray, sampleRate: Int): ByteArray {
            val totalDataLen = pcmData.size + 36
            val byteRate = sampleRate * 2
            val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
            header.put("RIFF".toByteArray(Charsets.US_ASCII))
            header.putInt(totalDataLen)
            header.put("WAVE".toByteArray(Charsets.US_ASCII))
            header.put("fmt ".toByteArray(Charsets.US_ASCII))
            header.putInt(16)
            header.putShort(1)
            header.putShort(1)
            header.putInt(sampleRate)
            header.putInt(byteRate)
            header.putShort(2)
            header.putShort(16)
            header.put("data".toByteArray(Charsets.US_ASCII))
            header.putInt(pcmData.size)

            val wav = ByteArray(44 + pcmData.size)
            System.arraycopy(header.array(), 0, wav, 0, 44)
            System.arraycopy(pcmData, 0, wav, 44, pcmData.size)
            return wav
        }
    }

    @SuppressLint("MissingPermission")
    private fun createBestAudioRecord(sampleRate: Int, bufferSize: Int): AudioRecord? {
        val sources = listOf(
            MediaRecorder.AudioSource.VOICE_RECOGNITION,
            MediaRecorder.AudioSource.MIC
        )
        for (src in sources) {
            val rec = runCatching {
                AudioRecord(
                    src,
                    sampleRate,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufferSize
                )
            }.getOrNull()
            if (rec != null && rec.state == AudioRecord.STATE_INITIALIZED) {
                return rec
            }
            runCatching { rec?.release() }
        }
        return null
    }

    private fun shortsToLittleEndianBytes(samples: ShortArray, count: Int): ByteArray {
        val out = ByteArray(count * 2)
        for (i in 0 until count) {
            val v = samples[i].toInt()
            out[i * 2] = (v and 0xFF).toByte()
            out[i * 2 + 1] = ((v ushr 8) and 0xFF).toByte()
        }
        return out
    }

    private fun encodePcm16ToWav(pcmData: ByteArray, sampleRate: Int): ByteArray {
        val totalDataLen = pcmData.size + 36
        val byteRate = sampleRate * 2 // 16-bit mono
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        header.put("RIFF".toByteArray(Charsets.US_ASCII))
        header.putInt(totalDataLen)
        header.put("WAVE".toByteArray(Charsets.US_ASCII))
        header.put("fmt ".toByteArray(Charsets.US_ASCII))
        header.putInt(16) // PCM fmt chunk size
        header.putShort(1) // PCM format
        header.putShort(1) // mono
        header.putInt(sampleRate)
        header.putInt(byteRate)
        header.putShort(2) // block align
        header.putShort(16) // bits per sample
        header.put("data".toByteArray(Charsets.US_ASCII))
        header.putInt(pcmData.size)

        val wav = ByteArray(44 + pcmData.size)
        System.arraycopy(header.array(), 0, wav, 0, 44)
        System.arraycopy(pcmData, 0, wav, 44, pcmData.size)
        return wav
    }
}
