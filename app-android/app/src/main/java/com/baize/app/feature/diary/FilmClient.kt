package com.baize.app.feature.diary

import android.content.Context
import android.media.ExifInterface
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.provider.MediaStore
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.ApiClient
import com.baize.app.data.model.DiaryEntryDto
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.UUID
import java.util.concurrent.TimeUnit

internal data class FilmInput(val uri: Uri, val date: String, val video: Boolean, val story: String = "")

internal fun filmSelection(diaries: List<DiaryEntryDto>, photos: List<AlbumPhoto>, days: Int): List<FilmInput> {
    val format = SimpleDateFormat("yyyy-MM-dd", Locale.US)
    val calendar = Calendar.getInstance()
    val end = format.format(calendar.time)
    calendar.add(Calendar.DATE, 1 - days)
    val start = format.format(calendar.time)
    val entries = diaries.sortedBy { it.createdAt }.sortedBy { it.body.isBlank() }.flatMap { entry ->
        entry.mediaItems.filter { it.kind == "image" || it.kind == "video" }.mapNotNull { item ->
            val rawTarget = item.localUri.ifBlank { item.remoteUrl.orEmpty() }
            if (rawTarget.isBlank()) return@mapNotNull null
            val title = entry.title.trim()
            val body = entry.body.trim()
            val story = if (body.startsWith("$title\n")) body else listOf(title, body).distinct().joinToString("\n").trim()
            FilmInput(Uri.parse(rawTarget), entry.createdAt.take(10), item.kind == "video", story.take(500))
        }
    }
    val importedAndDesk = photos
        .filter { it.source in setOf("相册", "桌搭归档", "随记") || it.source.contains("桌搭") }
        .map { FilmInput(Uri.parse(it.uri), it.day, it.videoFrame, it.caption.take(500)) }
    val available = (entries + importedAndDesk).filter {
        val scheme = it.uri.scheme?.lowercase(Locale.ROOT)
        it.date in start..end && (
            scheme == "file" || scheme == "content" || scheme == "http" || scheme == "https" ||
                it.uri.toString().startsWith('/')
            )
    }.distinctBy { it.uri }.sortedBy { it.date }
    if (days == 7) return available.distinctBy { it.date }
    if (available.size <= 12) return available
    return List(12) { index -> available[index * available.lastIndex / 11] }
}

internal fun pickedFilmInput(context: Context, uri: Uri): FilmInput {
    val resolver = context.contentResolver
    val video = resolver.getType(uri)?.startsWith("video/") == true
    val taken = runCatching {
        resolver.query(uri, arrayOf(MediaStore.MediaColumns.DATE_TAKEN), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst()) cursor.getLong(0).takeIf { it > 0 } else null
        }
    }.getOrNull()
    val day = SimpleDateFormat("yyyy-MM-dd", Locale.US)
    val date = taken?.let { day.format(Date(it)) } ?: runCatching {
        if (video) {
            val retriever = MediaMetadataRetriever()
            try {
                retriever.setDataSource(context, uri)
                val raw = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DATE)?.take(8)
                raw?.let { SimpleDateFormat("yyyyMMdd", Locale.US).parse(it)?.let(day::format) }
            } finally {
                retriever.release()
            }
        } else resolver.openInputStream(uri)?.use { stream ->
            ExifInterface(stream).getAttribute(ExifInterface.TAG_DATETIME_ORIGINAL)?.take(10)?.replace(':', '-')
        }
    }.getOrNull()
    return FilmInput(uri, date?.takeIf { it.matches(Regex("[1-9]\\d{3}-\\d{2}-\\d{2}")) } ?: day.format(Date()), video)
}

internal data class SavedFilm(val file: File, val title: String, val created: Long) {
    val date: String get() = SimpleDateFormat("yyyy.MM.dd  HH:mm", Locale.US).format(Date(created))
    val exportName: String get() = "$title-${SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date(created))}.mp4"
}

internal class FilmClient(private val context: Context) {
    private val owner = TokenManager.userId()
    private val directory = File(context.filesDir, "films/${UUID.nameUUIDFromBytes(owner.toByteArray())}")
    fun history(): List<SavedFilm> = directory.listFiles().orEmpty().filter {
        it.extension == "mp4" && it.isFile && it.length() > 0
    }.map { file ->
        val parts = file.nameWithoutExtension.split('_', limit = 3)
        val title = when (parts.getOrNull(1)) {
            "week" -> "我的周记"
            "month" -> "我的月记"
            "custom" -> "自选短片"
            else -> parts.getOrNull(1) ?: "往期短片"
        }
        SavedFilm(file, title, parts.first().toLongOrNull() ?: file.lastModified())
    }.sortedByDescending { it.created }

    fun delete(film: SavedFilm): Boolean {
        if (TokenManager.userId() != owner || film.file.parentFile != directory || film.file.extension != "mp4") return false
        return film.file.isFile && film.file.delete()
    }

    suspend fun generate(mode: String, items: List<FilmInput>, onReady: () -> Unit): SavedFilm = withContext(Dispatchers.IO) {
        require(items.isNotEmpty()) { "这段时间没有可用的本机素材，请试试自行上传。" }
        require(items.size <= 12) { "一次最多选择 12 份素材。" }
        require(!TokenManager.get().isNullOrBlank()) { "请先登录，再生成影片。" }
        val staging = File(context.cacheDir, "film-${UUID.randomUUID()}")
        staging.mkdirs()
        try {
            val form = MultipartBody.Builder().setType(MultipartBody.FORM).addFormDataPart("mode", mode)
            val manifest = JSONArray()
            var total = 0L
            val buffer = ByteArray(64 * 1024)
            items.forEachIndexed { index, item ->
                val rawStr = item.uri.toString()
                val isRemoteHttp = rawStr.startsWith("http://", ignoreCase = true) ||
                    rawStr.startsWith("https://", ignoreCase = true) ||
                    rawStr.startsWith("/static/", ignoreCase = true)
                val name = "$index.${if (item.video) "mp4" else "jpg"}"
                val file = File(staging, name)
                val mime = if (isRemoteHttp) {
                    "image/jpeg"
                } else {
                    val localUri = if (item.uri.scheme == null) Uri.fromFile(File(rawStr)) else item.uri
                    context.contentResolver.getType(localUri) ?: if (item.video) "video/mp4" else "image/jpeg"
                }
                if (isRemoteHttp) {
                    val resolvedUrl = com.baize.app.core.network.BaizeRealtimeClient.resolveServerMediaUrl(rawStr)
                        ?: throw IllegalArgumentException("远端照片地址无效，请刷新相册后重试。")
                    val dlReq = Request.Builder().url(resolvedUrl).build()
                    ApiClient.okHttpClient.newCall(dlReq).execute().use { dlResp ->
                        require(dlResp.isSuccessful) { "桌搭照片下载失败（${dlResp.code}），请检查网络连接。" }
                        val dlStream = requireNotNull(dlResp.body?.byteStream()) { "桌搭照片数据为空。" }
                        dlStream.use { input ->
                            file.outputStream().use { output ->
                                while (true) {
                                    currentCoroutineContext().ensureActive()
                                    val count = input.read(buffer)
                                    if (count < 0) break
                                    total += count
                                    require(total <= 48L * 1024 * 1024) { "素材超过 48 MB，请自行上传较短的片段。" }
                                    output.write(buffer, 0, count)
                                }
                            }
                        }
                    }
                } else {
                    val uri = if (item.uri.scheme == null) Uri.fromFile(File(rawStr)) else item.uri
                    requireNotNull(context.contentResolver.openInputStream(uri)) { "素材读取失败，请重新选择。" }.use { input ->
                        file.outputStream().use { output ->
                            while (true) {
                                currentCoroutineContext().ensureActive()
                                val count = input.read(buffer)
                                if (count < 0) break
                                total += count
                                require(total <= 48L * 1024 * 1024) { "素材超过 48 MB，请自行上传较短的片段。" }
                                output.write(buffer, 0, count)
                            }
                        }
                    }
                }
                manifest.put(JSONObject().put("date", item.date).put("story", item.story))
                form.addFormDataPart("files", name, file.asRequestBody(mime.toMediaType()))
            }
            form.addFormDataPart("manifest", manifest.toString())
            require(TokenManager.userId() == owner) { "账号已切换，请重新生成。" }
            val request = Request.Builder().url(TokenManager.baseUrl().trimEnd('/') + "/diary/film").post(form.build()).build()
            val client = ApiClient.okHttpClient.newBuilder().connectionPool(okhttp3.ConnectionPool(0, 1, TimeUnit.SECONDS))
                .callTimeout(480, TimeUnit.SECONDS)
                .readTimeout(480, TimeUnit.SECONDS).writeTimeout(90, TimeUnit.SECONDS).retryOnConnectionFailure(false).build()
            withContext(Dispatchers.Main) { onReady() }
            client.newCall(request).execute().use { response ->
                val body = response.body
                if (!response.isSuccessful || body?.contentType()?.subtype != "mp4") {
                    val message = runCatching {
                        val error = JSONObject(response.peekBody(4096).string())
                        error.optString("msg").ifBlank { error.optString("detail") }
                    }.getOrNull()
                    throw IllegalArgumentException(message?.takeIf { it.isNotBlank() }?.take(100) ?: "生成失败（${response.code}），请稍后重试。")
                }
                val pending = File(staging, "result.mp4")
                body.byteStream().use { input -> pending.outputStream().use { input.copyTo(it) } }
                require(TokenManager.userId() == owner) { "账号已切换，请重新生成。" }
                directory.mkdirs()
                val saved = File(directory, "${System.currentTimeMillis()}_${mode}_${UUID.randomUUID()}.mp4")
                require(pending.length() > 0 && pending.renameTo(saved)) { "保存失败，请检查可用空间。" }
                history().first { it.file == saved }
            }
        } finally {
            staging.deleteRecursively()
        }
    }
}
