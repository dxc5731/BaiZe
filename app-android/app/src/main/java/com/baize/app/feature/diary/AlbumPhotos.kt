package com.baize.app.feature.diary

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.graphics.Typeface
import android.media.ExifInterface
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.util.Base64
import android.util.LruCache
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.ApiClient
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.data.model.DiaryEntryDto
import com.baize.app.data.repository.ConversationRepository
import com.google.android.gms.tasks.Tasks
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.label.ImageLabeling
import com.google.mlkit.vision.label.defaults.ImageLabelerOptions
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlin.math.max

internal data class AlbumPhoto(
    val day: String,
    val uri: String,
    val source: String,
    val caption: String = "",
    val fallback: String? = null,
    val diaryId: String? = null,
    val videoFrame: Boolean = false
)

internal class AlbumPhotos(private val context: Context) {
    private val owner = TokenManager.userId()
    private val prefs = context.getSharedPreferences("album_$owner", Context.MODE_PRIVATE)
    internal val directory = File(context.filesDir, "album_${UUID.nameUUIDFromBytes(owner.toByteArray())}")
    val numerals by lazy { Typeface.createFromAsset(context.assets, "AbrilFatface-Regular.ttf") }
    private val cache = object : LruCache<String, Bitmap>(16 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Bitmap) = value.allocationByteCount
    }

    var chat: Boolean
        get() = prefs.getBoolean("chat", false)
        set(value) = prefs.edit().putBoolean("chat", value).apply()

    var desk: Boolean
        get() = prefs.getBoolean("desk", true)
        set(value) = prefs.edit().putBoolean("desk", value).apply()

    var automatic: Boolean
        get() = prefs.getBoolean("automatic", false)
        set(value) = prefs.edit().putBoolean("automatic", value).apply()

    private fun key(photo: AlbumPhoto) = UUID.nameUUIDFromBytes(photo.uri.toByteArray()).toString()
    private fun captionKey(photo: AlbumPhoto) = "text:${photo.day}:${key(photo)}"

    fun excludeDiary(starId: String) {
        prefs.edit().putBoolean("removed:$starId", true).apply()
    }

    private fun toChinaLocalDay(rawIso: String?): String {
        val trimmed = rawIso?.trim().orEmpty()
        if (trimmed.isEmpty()) return ""
        return runCatching {
            val inst = Instant.parse(trimmed)
            DateTimeFormatter.ISO_LOCAL_DATE.withZone(ZoneId.of("Asia/Shanghai")).format(inst)
        }.getOrElse {
            trimmed.take(10)
        }
    }

    // 同步云端统一相册聚合接口 GET /api/v1/album/photos（含未闭合活跃桌搭会话抓拍、高清留影、实景快照及全部星辰归档）
    suspend fun refreshArchives(diaries: List<DiaryEntryDto>) {
        if (TokenManager.isDemoMode() || TokenManager.get().isNullOrBlank()) return
        val localIds = diaries.mapNotNull { it.starId }.toSet()
        val editor = prefs.edit()

        // 1. 首选直接拉取后端统一精选相册流（无需等待会话凝星即可实时呈现嵌入式端干净原图）
        val directFeed = try {
            ApiClient.api.albumPhotos().data
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            null
        }
        if (directFeed != null && TokenManager.userId() == owner) {
            val feedArray = JSONArray()
            for (item in directFeed) {
                val sid = item.starId
                if (sid != null && (sid in localIds || prefs.getBoolean("removed:$sid", false))) continue
                val path = BaizeRealtimeClient.resolveServerMediaUrl(item.url)?.toHttpUrlOrNull()?.encodedPath ?: continue
                if (!path.startsWith("/static/image/")) continue
                val day = item.day.takeIf { it.matches(DATE) } ?: toChinaLocalDay(item.createdAt)
                if (!day.matches(DATE)) continue
                feedArray.put(
                    JSONObject()
                        .put("day", day)
                        .put("path", path)
                        .put("source", item.source.ifBlank { "桌搭归档" })
                        .put("caption", item.caption)
                        .put("star_id", sid.orEmpty())
                )
            }
            editor.putString("remote_feed_v2", feedArray.toString())
        }

        // 2. 兼容回退：遍历星辰列表补齐未在 directFeed 中覆盖的历史归档
        val stars = runCatching { ConversationRepository().fetchRemoteStarsAllScopes() }.getOrDefault(emptyList())
        for (star in stars) {
            currentCoroutineContext().ensureActive()
            if (TokenManager.userId() != owner) return
            if (star.isDemo || star.userId != owner || star.id in localIds || prefs.getBoolean("removed:${star.id}", false)) continue
            val channel = ConversationRepository.normalizeSourceChannel(star.sourceChannel, star.source, deviceId = star.deviceId)
            if (channel != "diary" && !(desk && channel == "desk_device")) continue
            val day = toChinaLocalDay(star.starTime ?: star.createdAt)
            if (!day.matches(DATE)) continue
            val record = "archive:$channel:$day:${star.id}"
            val cachedSet = prefs.getStringSet(record, null)
            if (!cachedSet.isNullOrEmpty()) continue

            val fromScene = star.sceneImages.orEmpty()
                .mapNotNull { BaizeRealtimeClient.resolveServerMediaUrl(it)?.toHttpUrlOrNull()?.encodedPath }
                .filter { it.startsWith("/static/image/") }
                .toSet()

            val paths = if (fromScene.isNotEmpty()) {
                fromScene
            } else {
                val session = star.sessionId ?: continue
                val messages = try {
                    ApiClient.api.sessionMessages(session).data ?: continue
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (_: Exception) {
                    continue
                }
                val owned = messages.filter { it.role == "user" && (it.userId.isNullOrBlank() || it.userId == owner) }
                owned.flatMap { it.attachments.orEmpty() }
                    .mapNotNull { BaizeRealtimeClient.resolveServerMediaUrl(it)?.toHttpUrlOrNull()?.encodedPath }
                    .filter { it.startsWith("/static/image/") }
                    .toSet()
            }
            if (paths.isNotEmpty()) {
                editor.putStringSet(record, paths)
                val caption = star.title.takeIf { it.isNotBlank() }?.take(64)
                if (!caption.isNullOrBlank()) {
                    editor.putString("excerpt:$record", caption)
                }
            }
        }
        if (TokenManager.userId() == owner) editor.apply()
    }

    fun collect(diaries: List<DiaryEntryDto>): List<AlbumPhoto> {
        val photos = mutableListOf<AlbumPhoto>()
        for (entry in diaries) {
            for (item in entry.mediaItems.filter { it.kind == "image" || it.kind == "video" }) {
                val uri = item.localUri.ifBlank { item.remoteUrl.orEmpty() }
                if (item.kind == "video" && Uri.parse(uri).scheme !in setOf("file", "content")) continue
                photos += AlbumPhoto(entry.createdAt.take(10), uri, "随记",
                    item.caption?.takeIf { it.isNotBlank() } ?: entry.body.lineSequence().firstOrNull { it.isNotBlank() }.orEmpty().take(64),
                    item.remoteUrl, entry.id, videoFrame = item.kind == "video")
            }
        }
        if (chat) {
            for (thread in LocalCacheStore.loadConversations()) {
                val messages = LocalCacheStore.loadConversationMessages(thread.id)
                for (message in messages.filter { it.role == "user" && it.sendStatus == "sent" }) {
                    message.imageUris.forEach { photos += AlbumPhoto(message.createdAt.take(10), it, "伴聊") }
                }
            }
        }
        if (desk && !TokenManager.isDemoMode()) {
            for (star in LocalCacheStore.loadStars()) {
                if (star.isDemo || star.userId != owner) continue
                val source = ConversationRepository.normalizeSourceChannel(star.sourceChannel, star.source, deviceId = star.deviceId)
                if (source != "desk_device") continue
                val day = toChinaLocalDay(star.starTime ?: star.createdAt)
                val starCaption = star.title.take(56)
                star.sceneImages.orEmpty().forEach {
                    val resolved = BaizeRealtimeClient.resolveServerMediaUrl(it) ?: it
                    photos += AlbumPhoto(day, resolved, "桌搭归档", starCaption)
                }
            }
        }
        if (!TokenManager.isDemoMode()) {
            val localIds = diaries.mapNotNull { it.starId }.toSet()
            val rawFeedJson = prefs.getString("remote_feed_v2", null)
            if (!rawFeedJson.isNullOrBlank()) {
                runCatching {
                    val arr = JSONArray(rawFeedJson)
                    for (i in 0 until arr.length()) {
                        val obj = arr.optJSONObject(i) ?: continue
                        val sid = obj.optString("star_id")
                        if (sid.isNotBlank() && (sid in localIds || prefs.getBoolean("removed:$sid", false))) continue
                        val src = obj.optString("source", "桌搭归档")
                        if (src != "随记" && !desk) continue
                        val day = obj.optString("day")
                        val path = obj.optString("path")
                        val url = BaizeRealtimeClient.resolveServerMediaUrl(path) ?: continue
                        val cap = obj.optString("caption")
                        photos += AlbumPhoto(day, url, src, cap)
                    }
                }
            }
            for (record in prefs.all.keys.filter { it.startsWith("archive:") }.sorted()) {
                val parts = record.split(':')
                if (parts.size < 4) continue
                val channel = parts[1]
                val day = parts[2]
                val starId = parts[3]
                if (starId in localIds || prefs.getBoolean("removed:$starId", false)) continue
                if (channel == "desk_device" && !desk) continue
                val source = if (channel == "diary") "随记" else "桌搭归档"
                val caption = prefs.getString("excerpt:$record", null).orEmpty()
                for (path in prefs.getStringSet(record, emptySet()).orEmpty().sorted()) {
                    val url = BaizeRealtimeClient.resolveServerMediaUrl(path) ?: continue
                    photos += AlbumPhoto(day, url, source, caption)
                }
            }
        }
        directory.listFiles()?.filter { it.extension == "jpg" }?.sortedBy { it.lastModified() }?.forEach { file ->
            photos += AlbumPhoto(file.name.take(10), Uri.fromFile(file).toString(), "相册")
        }
        val seen = mutableSetOf<Pair<String, String>>()
        val visible = photos.filter { photo ->
            photo.uri.isNotBlank() && photo.day.matches(DATE) && !prefs.getBoolean("hide:${key(photo)}", false) &&
                seen.add(photo.day to photo.uri) && (photo.fallback.isNullOrBlank() || photo.fallback == photo.uri ||
                seen.add(photo.day to photo.fallback))
        }
        val imageDays = visible.filterNot { it.videoFrame }.mapTo(mutableSetOf()) { it.day }
        return visible.filterNot { it.videoFrame && it.day in imageDays }.map { photo ->
            val legacy = prefs.getString("text:${key(photo)}", null)
            val suggestion = prefs.getString("suggested:${captionKey(photo)}", null)
            val defaultText = legacy ?: photo.caption.ifBlank { suggestion.orEmpty() }
            photo.copy(caption = prefs.getString(captionKey(photo), defaultText).orEmpty(),
                fallback = photo.fallback ?: prefs.getString("remote:${key(photo)}", null))
        }.sortedWith(compareBy<AlbumPhoto> { it.day }
            .thenBy { prefs.getString("cover:${it.day}", null) != key(it) }
            .thenBy { when (it.source) {
                "随记" -> 0
                "桌搭归档" -> 1
                "相册" -> 2
                else -> 3
            } })
    }

    fun cover(photo: AlbumPhoto) = prefs.edit().putString("cover:${photo.day}", key(photo)).apply()

    fun caption(photo: AlbumPhoto, text: String) = prefs.edit().putString(captionKey(photo), text).apply()

    fun resetCaption(photo: AlbumPhoto) {
        prefs.edit().remove(captionKey(photo)).remove("text:${key(photo)}")
            .remove("suggested:${captionKey(photo)}").apply()
    }

    fun suggestIfEmpty(photo: AlbumPhoto, text: String): Boolean {
        if (!automatic || photo.caption.isNotBlank() || prefs.contains(captionKey(photo)) || prefs.contains("text:${key(photo)}")) return false
        prefs.edit().putString("suggested:${captionKey(photo)}", text).apply()
        return true
    }

    fun hide(photo: AlbumPhoto) {
        prefs.edit().putBoolean("hide:${key(photo)}", true).apply()
    }

    fun restoreHidden() {
        val editor = prefs.edit()
        prefs.all.keys.filter { it.startsWith("hide:") }.forEach { editor.remove(it) }
        editor.apply()
    }

    fun import(uri: Uri, day: String, replace: Boolean): AlbumPhoto {
        val bitmap = requireNotNull(decode(uri.toString(), 2400))
        directory.mkdirs()
        val file = File(directory, "$day-${UUID.randomUUID()}.jpg")
        val temporary = File(directory, "${file.name}.part")
        try {
            temporary.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.JPEG, 94, it)) }
            check(temporary.renameTo(file))
        } finally {
            temporary.delete()
        }
        return AlbumPhoto(day, Uri.fromFile(file).toString(), "相册").also { if (replace) cover(it) }
    }

    suspend fun upload(photo: AlbumPhoto): Boolean {
        if (TokenManager.userId() != owner || TokenManager.isDemoMode()) return false
        val url = ConversationRepository().uploadUriMedia(context, Uri.parse(photo.uri), "image")
        if (url == photo.uri || url.startsWith("local://") || url.isBlank()) return false
        prefs.edit().putString("remote:${key(photo)}", url).apply()
        return true
    }

    fun suggest(photo: AlbumPhoto): String? {
        val bitmap = load(photo, 640) ?: return null
        val labeler = ImageLabeling.getClient(ImageLabelerOptions.DEFAULT_OPTIONS)
        return try {
            val labels = Tasks.await(labeler.process(InputImage.fromBitmap(bitmap, 0)), 8, TimeUnit.SECONDS)
            labels.sortedByDescending { it.confidence }.firstNotNullOfOrNull { label ->
                val name = label.text.lowercase()
                val threshold = if (name == "food") 0.95f else 0.72f
                suggestions[name]?.takeIf { label.confidence >= threshold }
            }
        } finally {
            labeler.close()
        }
    }

    fun load(photo: AlbumPhoto, size: Int): Bitmap? {
        val token = "$size:${key(photo)}"
        cache.get(token)?.let { return it }
        val image = if (photo.videoFrame) firstFrame(photo.uri, size) else {
            decode(photo.uri, size) ?: photo.fallback?.takeIf { it != photo.uri }?.let { decode(it, size) }
        }
        if (image != null && size <= 1280) cache.put(token, image)
        return image
    }

    private fun firstFrame(raw: String, size: Int): Bitmap? = runCatching {
        val retriever = MediaMetadataRetriever()
        try {
            retriever.setDataSource(context, Uri.parse(raw))
            if (Build.VERSION.SDK_INT >= 27) {
                retriever.getScaledFrameAtTime(0L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, size, size)
            } else {
                val frame = retriever.getFrameAtTime(0L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC) ?: return null
                val scale = size.toFloat() / max(frame.width, frame.height)
                if (scale >= 1f) frame else Bitmap.createScaledBitmap(frame,
                    (frame.width * scale).toInt().coerceAtLeast(1), (frame.height * scale).toInt().coerceAtLeast(1), true)
            }
        } finally {
            retriever.release()
        }
    }.getOrNull()

    private fun decode(raw: String, size: Int): Bitmap? = runCatching {
        val uri = Uri.parse(raw)
        when {
            uri.scheme == "file" || uri.scheme == "content" -> decodeSampled(size) {
                requireNotNull(context.contentResolver.openInputStream(uri))
            }
            raw.startsWith("data:image/") -> {
                val bytes = Base64.decode(raw.substringAfter("base64,"), Base64.DEFAULT)
                decodeSampled(size) { bytes.inputStream() }
            }
            else -> {
                val url = BaizeRealtimeClient.resolveServerMediaUrl(raw)?.toHttpUrlOrNull() ?: return null
                val base = TokenManager.baseUrl().toHttpUrlOrNull() ?: return null
                if (url.scheme != base.scheme || url.host != base.host || url.port != base.port ||
                    !url.encodedPath.startsWith("/static/image/") || TokenManager.userId() != owner) return null
                val call = ApiClient.okHttpClient.newCall(Request.Builder().url(url).build())
                call.timeout().timeout(7, TimeUnit.SECONDS)
                call.execute().use { response ->
                    if (!response.isSuccessful) return null
                    val body = response.body ?: return null
                    if (body.contentLength() > 20 * 1024 * 1024) return null
                    val bytes = body.bytes()
                    decodeSampled(size) { bytes.inputStream() }
                }
            }
        }
    }.getOrNull()

    private fun decodeSampled(size: Int, open: () -> InputStream): Bitmap? {
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        open().use { BitmapFactory.decodeStream(it, null, options) }
        if (options.outWidth < 1 || options.outHeight < 1) return null
        options.inJustDecodeBounds = false
        val longest = max(options.outWidth, options.outHeight)
        while (longest / options.inSampleSize.coerceAtLeast(1) > size * 1.5) {
            options.inSampleSize = options.inSampleSize.coerceAtLeast(1) * 2
        }
        val image = open().use { BitmapFactory.decodeStream(it, null, options) } ?: return null
        val orientation = runCatching { open().use { ExifInterface(it).getAttributeInt(ExifInterface.TAG_ORIENTATION, 1) } }.getOrDefault(1)
        if (orientation == 1) return image
        val matrix = Matrix().apply {
            when (orientation) {
                3, 4 -> setRotate(180f)
                5, 6 -> setRotate(90f)
                7, 8 -> setRotate(270f)
            }
            if (orientation in listOf(2, 4, 5, 7)) postScale(-1f, 1f)
        }
        return Bitmap.createBitmap(image, 0, 0, image.width, image.height, matrix, true)
    }

    private companion object {
        val DATE = Regex("\\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\\d|3[01])")
        val suggestions = mapOf(
            "field" to "田野里，风有了形状。", "grass" to "风轻轻掠过草尖。",
            "wheat" to "风一吹，麦穗就起了波浪。", "agriculture" to "留一页给田间的日光。",
            "sunset" to "天色一点点暗下来，晚霞还在。", "sky" to "抬头时，刚好看见这片天。",
            "flower" to "这一页，留给花开的样子。", "plant" to "镜头里，藏着一点绿意。",
            "mountain" to "把远处的山，收进今天这一页。", "lake" to "湖面收下了天光。",
            "water" to "这一刻的水光，留在相册里。", "beach" to "走到海边，捡了一段时光。",
            "food" to "给这一餐留个纪念。", "coffee" to "一杯咖啡的时间。",
            "cat" to "今天的镜头，分给猫咪。", "dog" to "今天的主角是小狗。",
            "tree" to "树影也有自己的轮廓。", "building" to "把这座建筑的轮廓收进相册。",
            "city" to "城市的一角，定格在这里。", "cloud" to "云在这一刻停了下来。",
            "book" to "书页之间，留一小段时间。", "snow" to "这一页，落了雪。",
            "night" to "给夜色留一页。", "road" to "这一段路，值得再看一眼。"
        )
    }
}
