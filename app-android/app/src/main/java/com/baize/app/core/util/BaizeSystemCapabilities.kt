package com.baize.app.core.util

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.pdf.PdfDocument
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaMetadataRetriever
import android.media.MediaPlayer
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.core.content.FileProvider
import com.baize.app.R
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.data.model.AudioTrackDto
import com.baize.app.data.model.DailyLotDto
import com.baize.app.data.model.NineTendencyScoresDto
import com.baize.app.data.model.WearableHealthSnapshotDto
import com.baize.app.data.repository.ConversationRepository
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import kotlin.math.sqrt

/**
 * 1. 二十四节气、公农历与传统三候物候精确计算器（纯 Kotlin 零外部依赖）
 */
object SolarTermCalculator {
    data class TianShiInfo(
        val dateText: String,
        val lunarApprox: String,
        val solarTerm: String,
        val pentad: String,
        val healthTip: String
    )

    private val TERM_NAMES = arrayOf(
        "小寒", "大寒", "立春", "雨水", "惊蛰", "春分",
        "清明", "谷雨", "立夏", "小满", "芒种", "夏至",
        "小暑", "大暑", "立秋", "处暑", "白露", "秋分",
        "寒露", "霜降", "立冬", "小雪", "大雪", "冬至"
    )

    private val TERM_PENTADS = mapOf(
        "立春" to ("东风解冻" to "春气始生，宜早睡早起，微步庭院"),
        "雨水" to ("鸿雁来宾" to "春雨绵密，宜健脾祛湿，少食寒凉"),
        "惊蛰" to ("桃始华" to "阳气升发，宜舒展筋骨，戒怒平心"),
        "春分" to ("玄鸟至" to "昼夜均平，宜调和肝脾，饮玫瑰温茶"),
        "清明" to ("桐始华" to "踏青舒怀，宜柔肝明目，防春风受凉"),
        "谷雨" to ("萍始生" to "雨生百谷，宜温饮陈皮水，通畅气机"),
        "立夏" to ("蝼蝈鸣" to "夏木成荫，宜静心养神，午间小憩片刻"),
        "小满" to ("苦菜秀" to "小得盈满，宜清淡饮食，莫贪冰饮"),
        "芒种" to ("螳螂生" to "仲夏暑湿，宜晚睡早起，汗后温水擦拭"),
        "夏至" to ("鹿角解" to "阳极阴生，宜养心安神，避正午烈日"),
        "小暑" to ("温风至" to "暑热渐盛，宜心静自然凉，温水护脾胃"),
        "大暑" to ("腐草为萤" to "伏天湿热，宜顾护津液，少动肝火"),
        "立秋" to ("凉风至" to "秋意初见，宜收敛神气，润肺生津"),
        "处暑" to ("鹰乃祭鸟" to "暑退秋爽，宜早卧早起，缓解秋乏"),
        "白露" to ("鸿雁来" to "露凝而白，宜添衣护腹，睡前温水泡脚"),
        "秋分" to ("雷乃收声" to "秋燥渐起，宜温润饮食，调畅呼吸"),
        "寒露" to ("鸿雁来宾" to "露寒将凝，宜暖足护肩，少熬夜伤阴"),
        "霜降" to ("草木黄落" to "秋末冬初，宜平补脾胃，向暖而居"),
        "立冬" to ("水始冰" to "万物闭藏，宜早卧晚起，温茶暖手"),
        "小雪" to ("虹藏不见" to "寒气渐升，宜温饮护脾，晒背纳阳"),
        "大雪" to ("鹖鴠不鸣" to "仲冬夜长，宜藏精养神，睡前揉神门穴"),
        "冬至" to ("蚯蚓结" to "一阳来复，宜静养元气，避寒就温"),
        "小寒" to ("雁北乡" to "岁寒深处，宜暖胃护颈，缓步微汗"),
        "大寒" to ("鸡始乳" to "冬尽春回，宜安顿身心，静待新芽")
    )

    // 21 世纪各节气 C 常数（寿星天文历近似公式）
    private val C_21 = doubleArrayOf(
        5.4055, 20.12, 3.87, 18.73, 5.63, 20.646,
        4.81, 20.1, 5.52, 21.04, 5.678, 21.37,
        7.108, 22.83, 7.5, 23.13, 7.646, 23.042,
        8.318, 23.438, 7.438, 22.36, 7.18, 21.94
    )

    private fun termDayOfMonth(year: Int, termIndex: Int): Int {
        val y = year % 100
        val d = 0.2422
        val l = (y - 1) / 4
        return (y * d + C_21[termIndex]).toInt() - l
    }

    fun computeToday(cal: Calendar = Calendar.getInstance()): TianShiInfo {
        val year = cal.get(Calendar.YEAR)
        val month = cal.get(Calendar.MONTH) + 1 // 1..12
        val day = cal.get(Calendar.DAY_OF_MONTH)

        val idx1 = (month - 1) * 2
        val idx2 = idx1 + 1
        val d1 = termDayOfMonth(year, idx1)
        val d2 = termDayOfMonth(year, idx2)

        val termName = when {
            day >= d2 -> TERM_NAMES[idx2]
            day >= d1 -> TERM_NAMES[idx1]
            else -> TERM_NAMES[(idx1 + 23) % 24]
        }
        val (pentad, tip) = TERM_PENTADS[termName] ?: ("物候流转" to "顺时起居，温饮养心")
        val dateStr = String.format(Locale.CHINA, "%02d月%02d日", month, day)

        // 轻量农历月日换算展示（满足顶部天时雅致题铭）
        val lunarMonths = arrayOf("正月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "冬月", "腊月")
        val lunarDays = arrayOf(
            "初一", "初二", "初三", "初四", "初五", "初六", "初七", "初八", "初九", "初十",
            "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十",
            "廿一", "廿二", "廿三", "廿四", "廿五", "廿六", "廿七", "廿八", "廿九", "三十"
        )
        val dayOfYear = cal.get(Calendar.DAY_OF_YEAR)
        val approxLunarOffset = (dayOfYear + 18) % 354
        val lMonth = lunarMonths[(approxLunarOffset / 30) % 12]
        val lDay = lunarDays[approxLunarOffset % 30]

        return TianShiInfo(
            dateText = dateStr,
            lunarApprox = "$lMonth$lDay",
            solarTerm = termName,
            pentad = pentad,
            healthTip = tip
        )
    }

    /**
     * 按签号或标题哈希确定性映射正统吉凶签等（严格 ~88% 吉签、~12% 温和提醒平签，绝无“大凶”）：
     * - "01" / "03" -> "大吉"
     * - "04" / "05" -> "中吉"
     * - "02" / "07" / "08" -> "小吉"
     * - "06"（守拙藏锋） -> "平签"
     */
    fun resolveFortuneRank(signNo: String?, title: String? = null): String {
        val normalizedNo = signNo?.trim()?.padStart(2, '0').orEmpty()
        return when (normalizedNo) {
            "01", "03" -> "大吉"
            "04", "05" -> "中吉"
            "02", "07", "08" -> "小吉"
            "06" -> "平签"
            else -> {
                if (title?.contains("守拙") == true) return "平签"
                val bucket = kotlin.math.abs(("$normalizedNo:${title.orEmpty()}").hashCode()) % 8
                when (bucket) {
                    0, 2 -> "大吉"
                    3, 4 -> "中吉"
                    5 -> "平签"
                    else -> "小吉"
                }
            }
        }
    }

    fun generateDailyLot(userId: String, term: TianShiInfo): DailyLotDto {
        val today = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA).format(Date())
        // 离线兜底 8 签库（7 吉 1 平，签号与意象 1:1 对齐后端 fortunes.py SIGN_LIBRARY）
        val lots = listOf(
            DailyLotDto(
                date = today,
                title = "青云得路",
                poem = "青云得路玉堂春，万里东风一片新。",
                yiShort = "谋事、远行、会友",
                jiShort = "争执、贪多",
                whisper = "「${term.solarTerm} · ${term.pentad}」时节，今日宜乘势而上，把握清晨光景，诸事顺遂。",
                signNo = "01",
                fortuneRank = "大吉",
                source = "local_fallback"
            ),
            DailyLotDto(
                date = today,
                title = "静水流深",
                poem = "静水汤汤不显波，深潭之下有龙卧。",
                yiShort = "读书、思考、蓄力",
                jiShort = "急进、炫耀",
                whisper = "锋芒不必尽露，沉住气便是修行。${term.healthTip}，今日所蓄之力来日自有回响。",
                signNo = "02",
                fortuneRank = "小吉",
                source = "local_fallback"
            ),
            DailyLotDto(
                date = today,
                title = "月满西楼",
                poem = "月满西楼桂影浮，清辉照我上高楼。",
                yiShort = "团聚、叙旧、赏景",
                jiShort = "远行、夜归",
                whisper = "清辉正好，宜与亲近之人共话家常。心头挂念者，今日不妨问一声安好。",
                signNo = "03",
                fortuneRank = "大吉",
                source = "local_fallback"
            ),
            DailyLotDto(
                date = today,
                title = "竹报平安",
                poem = "疏竹一枝报平安，风过闲庭心自宽。",
                yiShort = "安居、休整、写字",
                jiShort = "搬迁、奔波",
                whisper = "急事缓办，缓事安心。今日如庭前翠竹，守得住安稳，看得见从容。",
                signNo = "04",
                fortuneRank = "中吉",
                source = "local_fallback"
            ),
            DailyLotDto(
                date = today,
                title = "云开见月",
                poem = "云散长空月正明，前路从此不须惊。",
                yiShort = "决断、启程、言明心意",
                jiShort = "迟疑、拖延",
                whisper = "前几日挂怀之事渐有转机，先拆一件最小的事动手，月光自会引路。",
                signNo = "05",
                fortuneRank = "中吉",
                source = "local_fallback"
            ),
            DailyLotDto(
                date = today,
                title = "守拙藏锋",
                poem = "大巧若拙锋不露，深耕自有岁月酬。",
                yiShort = "守成、修艺、倾听",
                jiShort = "争锋、冒进",
                whisper = "今日不必事事争先，慢半拍亦是护身养气。把功夫下在日常点滴处，白泽陪你静候花开。",
                signNo = "06",
                fortuneRank = "平签",
                source = "local_fallback"
            ),
            DailyLotDto(
                date = today,
                title = "雨润新芽",
                poem = "夜雨无声润新芽，静待春来发万枝。",
                yiShort = "学习、播种、结缘",
                jiShort = "催促、求速成",
                whisper = "新起头的事如同破土之芽，宜细心浇灌，不宜拔苗求快。耐心即是好时节。",
                signNo = "07",
                fortuneRank = "小吉",
                source = "local_fallback"
            ),
            DailyLotDto(
                date = today,
                title = "风雪夜归",
                poem = "风雪夜归灯犹在，一盏温茶慰长途。",
                yiShort = "归家、休憩、叙话",
                jiShort = "夜行、熬夜",
                whisper = "纵有奔忙疲惫，总有一灯相候。今晚早点放下屏幕，把心事交给温茶与安眠吧。",
                signNo = "08",
                fortuneRank = "小吉",
                source = "local_fallback"
            )
        )
        val hash = kotlin.math.abs(("$userId:$today").hashCode())
        return lots[hash % lots.size]
    }
}

/**
 * 2. 摇一摇传感器监听器（支持晃动手机弹出今日白泽灵签）
 */
class ShakeDetector(private val onShake: () -> Unit) : SensorEventListener {
    private var lastShakeTime = 0L

    override fun onSensorChanged(event: SensorEvent?) {
        if (event?.sensor?.type != Sensor.TYPE_ACCELEROMETER) return
        val gx = event.values[0] / SensorManager.GRAVITY_EARTH
        val gy = event.values[1] / SensorManager.GRAVITY_EARTH
        val gz = event.values[2] / SensorManager.GRAVITY_EARTH
        val gForce = sqrt(gx * gx + gy * gy + gz * gz)
        if (gForce > 2.25f) {
            val now = System.currentTimeMillis()
            if (now - lastShakeTime > 1500L) {
                lastShakeTime = now
                onShake()
            }
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
}

/**
 * 3. 五音伴眠真实长音频播放引擎（搭载 res/raw/five_tone_sleep.m4a 五音伴眠长曲）
 *    - 支持「手机本机播放 / 桌面白泽播放」通道切换
 *    - 支持播放/暂停、±15s 快退快进与进度条拖拽定位
 *    - 默认不定时（timerMinutes = 0）时自动无限循环播放；设定 1~55 分钟定时则精准倒计时并在尾段柔和渐弱停播
 */
object FiveToneAudioEngine {
    const val DEFAULT_TRACK_TITLE = "《黄帝内经》五音调神伴眠曲"

    data class PlaybackState(
        val isPlaying: Boolean = false,
        val trackCode: String = "wu-gong",
        val trackTitle: String = DEFAULT_TRACK_TITLE,
        val targetChannel: String = "phone", // phone | device
        val currentPositionMs: Int = 0,
        val durationMs: Int = 3_408_800,
        val timerMinutes: Int = 0, // 0 表示不定时（默认循环播放），1..55 表示定时分钟数
        val remainingSeconds: Int = 0,
        val totalSeconds: Int = 0,
        val volumeFactor: Float = 1f
    )

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val ioScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val playerLock = Any()
    @Volatile private var appContext: Context? = null
    @Volatile private var cachedRemoteTracks: List<AudioTrackDto> = emptyList()
    private var mediaPlayer: MediaPlayer? = null
    private var progressJob: Job? = null
    private var timerJob: Job? = null

    private val _state = MutableStateFlow(PlaybackState())
    val state: StateFlow<PlaybackState> = _state

    fun init(context: Context) {
        appContext = context.applicationContext
    }

    /** 将客户端曲目代号映射为后端 audio.py 严格校验的内置五音 track_id */
    fun resolveBackendTrackId(rawCode: String?): String {
        val key = rawCode?.trim()?.lowercase(Locale.ROOT).orEmpty()
        val mapped = when {
            key == "wu-jiao" || key.contains("jiao") || key.contains("角") -> "wu-jiao"
            key == "wu-zhi" || key.contains("zhi") || key.contains("徵") -> "wu-zhi"
            key == "wu-gong" || key.contains("gong") || key.contains("宫") -> "wu-gong"
            key == "wu-shang" || key.contains("shang") || key.contains("商") -> "wu-shang"
            key == "wu-yu" || key.contains("yu") || key.contains("羽") -> "wu-yu"
            else -> "wu-gong"
        }
        val tracks = cachedRemoteTracks
        return if (tracks.isEmpty() || tracks.any { it.id == mapped }) {
            mapped
        } else {
            tracks.first().id
        }
    }

    private fun preloadRemoteTracksIfNeeded() {
        if (cachedRemoteTracks.isNotEmpty() || TokenManager.get().isNullOrBlank()) return
        ioScope.launch {
            val remote = runCatching { ConversationRepository().fetchAudioTracks() }.getOrNull()
            if (!remote.isNullOrEmpty()) {
                cachedRemoteTracks = remote
            }
        }
    }

    private fun dispatchRemoteDeviceAudio(action: String, trackCode: String) {
        if (TokenManager.get().isNullOrBlank()) return
        ioScope.launch {
            runCatching {
                val repo = ConversationRepository()
                if (cachedRemoteTracks.isEmpty()) {
                    val fetched = repo.fetchAudioTracks()
                    if (fetched.isNotEmpty()) cachedRemoteTracks = fetched
                }
                val validTrackId = resolveBackendTrackId(trackCode)
                val vol = LocalCacheStore.loadConfig().deviceVolume.coerceIn(0, 100)
                repo.controlDeviceFiveToneAudio(
                    action = action,
                    trackCode = validTrackId,
                    volume = vol
                )
            }
        }
    }

    private fun ensurePlayer(context: Context? = null): MediaPlayer? {
        synchronized(playerLock) {
            if (context != null && appContext == null) {
                appContext = context.applicationContext
            }
            mediaPlayer?.let { return it }
            val ctx = appContext ?: return null
            val created = runCatching {
                MediaPlayer.create(
                    ctx,
                    R.raw.five_tone_sleep,
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build(),
                    AudioManager.AUDIO_SESSION_ID_GENERATE
                )?.apply {
                    isLooping = true
                    setVolume(1.0f, 1.0f)
                    setOnCompletionListener { mp ->
                        if (_state.value.timerMinutes == 0) {
                            runCatching {
                                mp.seekTo(0)
                                mp.start()
                            }
                        }
                    }
                }
            }.getOrNull()
            mediaPlayer = created
            if (created != null && created.duration > 0) {
                _state.value = _state.value.copy(durationMs = created.duration)
            }
            return created
        }
    }

    fun togglePlayPause(context: Context? = null) {
        if (_state.value.isPlaying) {
            pause()
        } else {
            play(context)
        }
    }

    fun play(context: Context? = null) {
        val mp = ensurePlayer(context)
        val cur = _state.value
        // 若此前定了时且倒计时已归零，重新开播时重置倒计时为 timerMinutes * 60
        val nextRemSec = when {
            cur.timerMinutes <= 0 -> 0
            cur.remainingSeconds > 0 -> cur.remainingSeconds
            else -> cur.timerMinutes * 60
        }
        val nextTotalSec = if (cur.timerMinutes > 0) cur.timerMinutes * 60 else 0

        synchronized(playerLock) {
            if (mp != null) {
                runCatching {
                    mp.isLooping = true
                    val vol = if (cur.targetChannel == "phone") 1f else 0f
                    mp.setVolume(vol, vol)
                    if (!mp.isPlaying) {
                        mp.start()
                    }
                }
            }
        }

        _state.value = cur.copy(
            isPlaying = true,
            durationMs = mp?.duration?.takeIf { it > 0 } ?: cur.durationMs,
            remainingSeconds = nextRemSec,
            totalSeconds = nextTotalSec,
            volumeFactor = 1f
        )

        preloadRemoteTracksIfNeeded()
        if (cur.targetChannel == "device") {
            dispatchRemoteDeviceAudio(action = "play", trackCode = cur.trackCode)
        }

        startProgressTicker()
        restartCountdownIfNeeded()
    }

    fun pause() {
        val prev = _state.value
        progressJob?.cancel()
        timerJob?.cancel()
        progressJob = null
        timerJob = null
        synchronized(playerLock) {
            runCatching {
                if (mediaPlayer?.isPlaying == true) {
                    mediaPlayer?.pause()
                }
            }
        }
        _state.value = prev.copy(isPlaying = false)
        if (prev.targetChannel == "device" && prev.isPlaying) {
            dispatchRemoteDeviceAudio(action = "stop", trackCode = prev.trackCode)
        }
    }

    fun stop() {
        val cur = _state.value
        progressJob?.cancel()
        timerJob?.cancel()
        progressJob = null
        timerJob = null
        synchronized(playerLock) {
            runCatching {
                if (mediaPlayer?.isPlaying == true) {
                    mediaPlayer?.pause()
                }
                mediaPlayer?.setVolume(1f, 1f)
            }
        }
        _state.value = cur.copy(
            isPlaying = false,
            remainingSeconds = if (cur.timerMinutes > 0) cur.timerMinutes * 60 else 0,
            volumeFactor = 1f
        )
        if (cur.targetChannel == "device" && cur.isPlaying) {
            dispatchRemoteDeviceAudio(action = "stop", trackCode = cur.trackCode)
        }
    }

    fun seekToMs(positionMs: Int, context: Context? = null) {
        val mp = ensurePlayer(context)
        val dur = mp?.duration?.takeIf { it > 0 } ?: _state.value.durationMs
        val clamped = positionMs.coerceIn(0, dur)
        synchronized(playerLock) {
            runCatching { mp?.seekTo(clamped) }
        }
        _state.value = _state.value.copy(currentPositionMs = clamped, durationMs = dur)
    }

    fun seekBySeconds(deltaSec: Int, context: Context? = null) {
        val base = synchronized(playerLock) {
            runCatching { mediaPlayer?.currentPosition }.getOrNull() ?: _state.value.currentPositionMs
        }
        seekToMs(base + deltaSec * 1000, context)
    }

    fun setTargetChannel(channel: String, context: Context? = null) {
        val normalized = if (channel == "device") "device" else "phone"
        val cur = _state.value
        if (cur.targetChannel == normalized) return
        ensurePlayer(context)
        synchronized(playerLock) {
            runCatching {
                val vol = if (normalized == "phone") cur.volumeFactor else 0f
                mediaPlayer?.setVolume(vol, vol)
                if (cur.isPlaying && mediaPlayer?.isPlaying == false) {
                    mediaPlayer?.start()
                }
            }
        }
        _state.value = cur.copy(targetChannel = normalized)

        if (normalized == "device") {
            preloadRemoteTracksIfNeeded()
            if (cur.isPlaying) {
                dispatchRemoteDeviceAudio(action = "play", trackCode = cur.trackCode)
            }
        } else if (cur.isPlaying) {
            // 从桌搭播放切回手机本机播放时，通知桌搭停止播报
            dispatchRemoteDeviceAudio(action = "stop", trackCode = cur.trackCode)
        }
    }

    /**
     * 设置定时分钟数：
     * - minutes <= 0：取消定时，进入默认无限循环播放模式
     * - minutes in 1..55：开启/重置对应分钟倒计时，尾段自动柔和渐弱停播
     */
    fun setTimerMinutes(minutes: Int) {
        val clamped = minutes.coerceIn(0, 55)
        timerJob?.cancel()
        timerJob = null

        val totalSec = clamped * 60
        synchronized(playerLock) {
            runCatching {
                mediaPlayer?.isLooping = true
                val vol = if (_state.value.targetChannel == "phone") 1f else 0f
                mediaPlayer?.setVolume(vol, vol)
            }
        }
        _state.value = _state.value.copy(
            timerMinutes = clamped,
            totalSeconds = totalSec,
            remainingSeconds = totalSec,
            volumeFactor = 1f
        )
        if (_state.value.isPlaying && clamped > 0) {
            restartCountdownIfNeeded()
        }
    }

    /**
     * 兼容对话流 WF1 five_tone_code 自动触发调用
     */
    fun start(
        trackCode: String = "wuyin",
        trackTitle: String = DEFAULT_TRACK_TITLE,
        targetChannel: String = "phone",
        durationMinutes: Int = 0
    ) {
        val clampedMin = durationMinutes.coerceIn(0, 55)
        _state.value = _state.value.copy(
            trackCode = trackCode,
            trackTitle = trackTitle,
            targetChannel = if (targetChannel == "device") "device" else "phone",
            timerMinutes = clampedMin,
            totalSeconds = clampedMin * 60,
            remainingSeconds = clampedMin * 60,
            volumeFactor = 1f
        )
        play()
    }

    private fun startProgressTicker() {
        progressJob?.cancel()
        progressJob = scope.launch {
            while (isActive && _state.value.isPlaying) {
                val posAndDur = synchronized(playerLock) {
                    val mp = mediaPlayer
                    if (mp != null) {
                        runCatching { mp.currentPosition to mp.duration }.getOrNull()
                    } else null
                }
                if (posAndDur != null) {
                    val (pos, dur) = posAndDur
                    _state.value = _state.value.copy(
                        currentPositionMs = pos.coerceAtLeast(0),
                        durationMs = if (dur > 0) dur else _state.value.durationMs
                    )
                } else {
                    val cur = _state.value
                    val nextPos = (cur.currentPositionMs + 250) % cur.durationMs.coerceAtLeast(1000)
                    _state.value = cur.copy(currentPositionMs = nextPos)
                }
                delay(250L)
            }
        }
    }

    private fun restartCountdownIfNeeded() {
        timerJob?.cancel()
        val cur = _state.value
        if (!cur.isPlaying || cur.timerMinutes <= 0) return

        timerJob = scope.launch {
            var left = cur.remainingSeconds.takeIf { it > 0 } ?: (cur.timerMinutes * 60)
            val total = cur.totalSeconds.takeIf { it > 0 } ?: left
            while (isActive && left > 0 && _state.value.isPlaying) {
                delay(1000L)
                if (!_state.value.isPlaying || _state.value.timerMinutes <= 0) return@launch
                left--
                val fadeWindow = (total * 0.15f).toInt().coerceIn(10, 45)
                val vol = if (left in 1 until fadeWindow) {
                    (left.toFloat() / fadeWindow.toFloat()).coerceIn(0.06f, 1f)
                } else {
                    1f
                }
                synchronized(playerLock) {
                    runCatching {
                        val chVol = if (_state.value.targetChannel == "phone") vol else 0f
                        mediaPlayer?.setVolume(chVol, chVol)
                    }
                }
                _state.value = _state.value.copy(remainingSeconds = left, volumeFactor = vol)
            }
            if (left <= 0 && _state.value.timerMinutes > 0) {
                stop()
            }
        }
    }
}

/**
 * 4. 媒体采集与视频首帧解析工具（服务于结契向导、全模态对话舱与多模态生活手札）
 */
object MediaCaptureHelper {
    fun createTempMediaUri(context: Context, prefix: String, ext: String): Pair<File, Uri> {
        val dir = File(context.cacheDir, "captured_media").apply { mkdirs() }
        val file = File(dir, "${prefix}_${System.currentTimeMillis()}.$ext")
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        return file to uri
    }

    fun readUriBytes(context: Context, uri: Uri): ByteArray? = runCatching {
        context.contentResolver.openInputStream(uri)?.use { it.readBytes() }
    }.getOrNull()

    data class VideoMeta(val durationSec: Int, val thumbnail: Bitmap?)

    fun extractVideoMeta(context: Context, uri: Uri): VideoMeta {
        val retriever = MediaMetadataRetriever()
        return try {
            retriever.setDataSource(context, uri)
            val durMs = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L
            val frame = retriever.getFrameAtTime(200_000L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC)
            VideoMeta(durationSec = (durMs / 1000L).toInt().coerceAtLeast(1), thumbnail = frame)
        } catch (_: Exception) {
            VideoMeta(durationSec = 0, thumbnail = null)
        } finally {
            runCatching { retriever.release() }
        }
    }
}

/**
 * 5. 双风格身心综合报告真实导出引擎（原生生成 PDF 文档 + 高清长图 PNG + 一键拉起系统分享）
 */
object ReportExportHelper {
    data class ReportExportPayload(
        val periodLabel: String,
        val nickname: String,
        val starCount: Int,
        val diaryCount: Int,
        val tendencies: NineTendencyScoresDto,
        val wearable: WearableHealthSnapshotDto,
        val archetypeTitle: String,
        val archetypeSubtitle: String,
        val archetypeTags: List<String>,
        val overallScore: Int,
        val spectrums: List<Triple<String, String, Int>>
    )

    private fun renderReportBitmap(payload: ReportExportPayload): Bitmap {
        val width = 1080
        val height = 2110
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.parseColor("#F4F8FC"))
        val primaryColor = Color.parseColor("#2B6091")
        val secondaryColor = Color.parseColor("#604590")
        val titleInk = Color.parseColor("#22303C")
        val subInk = Color.parseColor("#5F6D82")

        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = titleInk
            textSize = 46f
            typeface = Typeface.DEFAULT_BOLD
        }
        val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = subInk
            textSize = 25f
        }
        val dividerPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#DCE7F1")
            strokeWidth = 2f
        }
        fun drawDivider(y: Float) {
            canvas.drawLine(60f, y, width - 60f, y, dividerPaint)
        }
        val bodyPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#334155")
            textSize = 26f
        }
        val accentPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = primaryColor
            textSize = 30f
            typeface = Typeface.DEFAULT_BOLD
        }
        val heroTitlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = titleInk
            textSize = 40f
            typeface = Typeface.DEFAULT_BOLD
        }
        val scoreBigPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = primaryColor
            textSize = 68f
            typeface = Typeface.DEFAULT_BOLD
        }

        val dateStr = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA).format(Date())
        var y = 96f
        val mainTitle = "身心健康报告 · ${payload.periodLabel}"
        canvas.drawText(mainTitle, 60f, y, titlePaint)
        y += 44f
        canvas.drawText("生成日期 $dateStr  ·  星辰 ${payload.starCount} 颗  ·  随记 ${payload.diaryCount} 篇", 60f, y, subPaint)
        y += 42f

        drawDivider(y + 4f)
        canvas.drawText(payload.nickname, 88f, y + 56f, subPaint)
        canvas.drawText(payload.archetypeTitle, 92f, y + 118f, heroTitlePaint)
        var description = payload.archetypeSubtitle
        var descriptionY = y + 169f
        while (description.isNotEmpty()) {
            val count = bodyPaint.breakText(description, true, width - 350f, null).coerceAtLeast(1)
            canvas.drawText(description.take(count), 88f, descriptionY, bodyPaint)
            description = description.drop(count)
            descriptionY += 36f
        }
        val tagPaint = Paint(subPaint).apply { color = secondaryColor }
        canvas.drawText(payload.archetypeTags.joinToString("   "), 88f, descriptionY + 9f, tagPaint)
        canvas.drawText("${payload.overallScore}", width - 210f, y + 136f, scoreBigPaint)
        canvas.drawText("综合活力分", width - 220f, y + 180f, subPaint)
        y += 316f

        // 2. 四维心理与行为光谱比例条
        drawDivider(y)
        canvas.drawText("一、四维身心倾向光谱", 88f, y + 54f, accentPaint)
        val trackPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#E5ECF6") }
        val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
        val blueChart = Color.parseColor("#89B7DC")
        val lilacChart = Color.parseColor("#A99AD6")
        payload.spectrums.take(4).forEachIndexed { idx, (leftPole, rightPole, pct) ->
            fillPaint.color = if (idx % 2 == 0) blueChart else lilacChart
            val ry = y + 112f + idx * 64f
            canvas.drawText("$leftPole $pct%", 88f, ry, bodyPaint)
            val rightTxt = "${100 - pct}% $rightPole"
            canvas.drawText(rightTxt, width - 88f - bodyPaint.measureText(rightTxt), ry, subPaint)
            canvas.drawRoundRect(RectF(88f, ry + 12f, width - 88f, ry + 26f), 7f, 7f, trackPaint)
            val fw = (width - 176f) * (pct.coerceIn(10, 90) / 100f)
            canvas.drawRoundRect(RectF(88f, ry + 12f, 88f + fw, ry + 26f), 7f, 7f, fillPaint)
        }
        y += 396f

        // 3. 华为/小米运动健康风格三大核心体征深度透视
        drawDivider(y)
        val metricsTitle = if (payload.wearable.dataSource == "sandbox_demo") {
            "二、身体指标 · 示例数据"
        } else "二、睡眠·心率·活动核心体征"
        canvas.drawText(metricsTitle, 88f, y + 54f, accentPaint)
        canvas.drawText("• 夜间睡眠结构：总睡眠 ${payload.wearable.sleepHours ?: "—"}h  |  深睡 ${payload.wearable.deepSleepHours ?: "—"}h  |  质量评分 ${payload.wearable.sleepQualityScore ?: "—"} 分", 88f, y + 114f, bodyPaint)
        canvas.drawText("• 自主神经节律：静息心率 ${payload.wearable.restingHr ?: "—"} 次/分  |  压力指数 ${payload.wearable.stressIndex ?: "—"}", 88f, y + 168f, bodyPaint)
        canvas.drawText("• 身体活力指标：日均 ${payload.wearable.steps ?: "—"} 步  |  活跃 ${payload.wearable.activeMinutes ?: "—"} 分钟", 88f, y + 222f, bodyPaint)
        canvas.drawText("• 体态成分互通：体重 ${payload.wearable.weightKg ?: "—"} kg  |  BMI ${payload.wearable.bmi ?: "—"}  |  体脂率 ${payload.wearable.bodyFatPct ?: "—"}%", 88f, y + 276f, bodyPaint)
        y += 356f

        // 4. 九种体质倾向条形分布
        drawDivider(y)
        canvas.drawText("三、九种日常体质倾向画像", 88f, y + 54f, accentPaint)
        fillPaint.color = lilacChart
        payload.tendencies.asOrderedList().forEachIndexed { idx, (name, score) ->
            val rowY = y + 105f + idx * 35f
            canvas.drawText("${name}质", 88f, rowY, bodyPaint)
            canvas.drawRoundRect(RectF(230f, rowY - 20f, 880f, rowY - 4f), 8f, 8f, trackPaint)
            val fillW = 650f * (score.coerceIn(0, 100) / 100f)
            canvas.drawRoundRect(RectF(230f, rowY - 20f, 230f + fillW, rowY - 4f), 8f, 8f, fillPaint)
            canvas.drawText("$score", 904f, rowY, bodyPaint)
        }
        y += 466f

        // 5. 专属调养行动处方笺
        drawDivider(y)
        canvas.drawText("四、下阶段专属身心调养指南", 88f, y + 54f, accentPaint)
        canvas.drawText("1. 晨午焕活：连续伏案 90 分钟起身托天舒展，午后温泡陈皮玫瑰花茶。", 88f, y + 112f, bodyPaint)
        canvas.drawText("2. 经络舒压：晚间轻揉手腕神门穴与足背太冲穴各 2 分钟，引气归元。", 88f, y + 166f, bodyPaint)
        canvas.drawText("3. 助眠锚点：十一点前调暗屏幕配合五音伴眠与四七八慢呼吸安稳入眠。", 88f, y + 220f, bodyPaint)

        return bmp
    }

    suspend fun exportPdfAndShare(context: Context, payload: ReportExportPayload): Result<Uri> = withContext(Dispatchers.IO) {
        runCatching {
            val bmp = renderReportBitmap(payload)
            val pdf = PdfDocument()
            val pageInfo = PdfDocument.PageInfo.Builder(bmp.width, bmp.height, 1).create()
            val page = pdf.startPage(pageInfo)
            page.canvas.drawBitmap(bmp, 0f, 0f, null)
            pdf.finishPage(page)

            val dir = File(context.cacheDir, "reports").apply { mkdirs() }
            val file = File(dir, "白泽健康报告_${payload.periodLabel}_${System.currentTimeMillis()}.pdf")
            FileOutputStream(file).use { pdf.writeTo(it) }
            pdf.close()
            bmp.recycle()

            runCatching {
                com.baize.app.data.repository.ConversationRepository().uploadSample(file.readBytes(), file.name, "report")
            }

            FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        }
    }

    suspend fun exportLongImagePng(context: Context, payload: ReportExportPayload): Result<Uri> = withContext(Dispatchers.IO) {
        runCatching {
            val bmp = renderReportBitmap(payload)
            val filename = "白泽健康报告_${payload.periodLabel}_${System.currentTimeMillis()}.png"

            // 同步写入系统相册 Pictures/BaiZe 方便用户直接在相册查看
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val values = ContentValues().apply {
                    put(MediaStore.Images.Media.DISPLAY_NAME, filename)
                    put(MediaStore.Images.Media.MIME_TYPE, "image/png")
                    put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/BaiZe")
                }
                context.contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)?.let { galleryUri ->
                    context.contentResolver.openOutputStream(galleryUri)?.use { out ->
                        bmp.compress(Bitmap.CompressFormat.PNG, 100, out)
                    }
                }
            }

            val dir = File(context.cacheDir, "reports").apply { mkdirs() }
            val file = File(dir, filename)
            FileOutputStream(file).use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }
            bmp.recycle()

            runCatching {
                com.baize.app.data.repository.ConversationRepository().uploadSample(file.readBytes(), file.name, "report")
            }

            FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        }
    }

    fun launchSystemShare(context: Context, uri: Uri, mimeType: String, title: String) {
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = mimeType
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        context.startActivity(Intent.createChooser(intent, title).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
