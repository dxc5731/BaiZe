package com.baize.app.feature.starfield

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.pm.ActivityInfo
import android.graphics.Color as AndroidColor
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.HapticFeedbackConstants
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import java.io.File
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.baize.app.core.network.ApiClient
import com.baize.app.core.network.BaizeRealtimeClient
import okhttp3.Request
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.webview.WebViewBridge
import com.baize.app.data.model.StarDto
import com.baize.app.data.repository.ContinueStarOutcome
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.BaizeGlassAlertDialog
import com.baize.app.ui.components.BaizeToast
import com.baize.app.ui.components.BaizeToastWindowHost
import com.google.gson.Gson
import kotlinx.coroutines.launch
import org.json.JSONObject

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

/**
 * 3.3 版面二：【星野】（全屏横屏无黑边沉浸《观星图谱》）：
 * - 彻底解决异形屏/挖孔屏上部黑边（displayCutoutMode + 隐藏系统栏 + 星空全屏铺满）；
 * - 完备 6 事件 WebViewBridge 与星辰真后端操作（改标题/收藏/沉入星海/删除/重评/原对话拉取/双端续谈冲突确认）；
 * - 内置 WebView 渲染失败/崩溃原生 Compose 降级兜底页。
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun StarfieldScreen(
    modifier: Modifier = Modifier,
    onExitToHome: () -> Unit,
    onOpenSource: (StarDto) -> Unit,
    focusStarId: String? = null
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val repo = remember { ConversationRepository() }
    val gson = remember { Gson() }

    var bridgeRef by remember { mutableStateOf<WebViewBridge?>(null) }
    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    var webViewFailed by remember { mutableStateOf(false) }
    var fallbackStars by remember { mutableStateOf<List<StarDto>>(emptyList()) }

    var firstLoad by remember { mutableStateOf(true) }
    // 删除星辰确认态
    var pendingDeleteStar by remember { mutableStateOf<Pair<String, String>?>(null) }

    BackHandler {
        onExitToHome()
    }

    // 横屏沉浸全屏（铺满挖孔区、隐藏状态栏/导航栏消除黑边，离开时完整恢复竖屏与系统栏）
    DisposableEffect(Unit) {
        val activity = context.findActivity()
        val window = activity?.window
        if (window != null) {
            WindowCompat.setDecorFitsSystemWindows(window, false)
            window.statusBarColor = AndroidColor.TRANSPARENT
            window.navigationBarColor = AndroidColor.TRANSPARENT
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                window.attributes = window.attributes.apply {
                    layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
                }
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                window.attributes = window.attributes.apply {
                    layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
                }
            }
            val controller = WindowInsetsControllerCompat(window, window.decorView)
            controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            controller.hide(WindowInsetsCompat.Type.systemBars())
        }
        activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        onDispose {
            activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
            window?.decorView?.postDelayed({
                val controller = WindowInsetsControllerCompat(window, window.decorView)
                controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                controller.show(WindowInsetsCompat.Type.statusBars())
                controller.hide(WindowInsetsCompat.Type.navigationBars())
                androidx.core.view.ViewCompat.requestApplyInsets(window.decorView)
            }, 180L)
        }
    }

    fun pushStarsToWeb(bridge: WebViewBridge? = null, preloaded: List<StarDto>? = null) {
        scope.launch {
            val activeBridge = bridge ?: bridgeRef
            val stars = preloaded ?: repo.getAllStars()
            fallbackStars = stars
            val config = LocalCacheStore.loadConfig()
            activeBridge?.setStarData(gson.toJson(stars))
            activeBridge?.setUserConfig(gson.toJson(config))
            activeBridge?.setDeviceStatus(gson.toJson(mapOf("online" to BaizeRealtimeClient.deviceTelemetry.value.online)))
            if (activeBridge != null && firstLoad) {
                firstLoad = false
                focusStarId?.let { id -> activeBridge.send("openStar", gson.toJson(id)) }
            }
            val q = LocalCacheStore.consumePendingStarfieldSearchQuery()
            if (!q.isNullOrBlank()) {
                val webView = webViewRef
                Handler(Looper.getMainLooper()).post {
                    webView?.evaluateJavascript(
                        "window.__baize_onNative && window.__baize_onNative('applySearchQuery', ${gson.toJson(q)});",
                        null
                    )
                }
            }
        }
    }

    fun openSource(starId: String) {
        scope.launch {
            val star = repo.loadStarTranscript(starId).firstOrNull { it.id == starId }
                ?: fallbackStars.firstOrNull { it.id == starId }
            if (star != null) onOpenSource(star)
        }
    }

    LaunchedEffect(Unit) {
        while (true) {
            repo.fetchDevices()
            kotlinx.coroutines.delay(8_000)
        }
    }

    LaunchedEffect(Unit) {
        BaizeRealtimeClient.deviceTelemetry.collect { telemetry ->
            bridgeRef?.setDeviceStatus(gson.toJson(mapOf("online" to telemetry.online)))
        }
    }

    // 桌搭保存等服务端 star_created 事件实时推送时自动拉取最新 getAllStars 并刷新星野
    LaunchedEffect(Unit) {
        BaizeRealtimeClient.starCreatedEvents.collect {
            val latestStars = repo.getAllStars()
            pushStarsToWeb(bridgeRef, latestStars)
        }
    }

    Box(modifier = modifier.fillMaxSize().background(Color(0xFF0A1D38))) {
        if (webViewFailed) {
            StarfieldNativeFallbackView(
                stars = fallbackStars,
                onRetry = {
                    webViewFailed = false
                    webViewRef?.reload()
                },
                onExit = onExitToHome,
                onContinueStar = { star -> openSource(star.id) }
            )
        } else {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { ctx ->
                    WebView(ctx).apply {
                        layoutParams = ViewGroup.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.MATCH_PARENT
                        )
                        setBackgroundColor(AndroidColor.parseColor("#0A1D38"))
                        overScrollMode = WebView.OVER_SCROLL_NEVER
                        settings.apply {
                            javaScriptEnabled = true
                            domStorageEnabled = true
                            allowFileAccess = true
                            allowContentAccess = true
                            loadWithOverviewMode = true
                            useWideViewPort = true
                            mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
                            cacheMode = WebSettings.LOAD_NO_CACHE
                        }
                        webChromeClient = WebChromeClient()

                        val bridge = WebViewBridge(this) { event, payload ->
                            when (event) {
                                "navigateBack" -> onExitToHome()
                                "requestNativeFeature" -> {
                                    val obj = runCatching { JSONObject(payload) }.getOrNull() ?: return@WebViewBridge
                                    when (obj.optString("feature")) {
                                        "toast" -> BaizeToast.show(obj.optString("message"))
                                        "haptic" -> performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
                                        "reload" -> pushStarsToWeb(bridgeRef)
                                    }
                                }
                                "onUserAction" -> {
                                    val obj = runCatching { JSONObject(payload) }.getOrNull() ?: return@WebViewBridge
                                    when (obj.optString("action")) {
                                        "open_source" -> openSource(obj.optString("starId"))
                                        "continue_device" -> {
                                            val starId = obj.optString("starId")
                                            val title = obj.optString("title", "该记忆星辰")
                                            scope.launch {
                                                if (!BaizeRealtimeClient.deviceTelemetry.value.online) {
                                                    BaizeToast.show("桌搭未连接")
                                                    return@launch
                                                }
                                                when (val outcome = repo.continueFromStar(starId, "device")) {
                                                    is ContinueStarOutcome.PendingDevice -> BaizeToast.show(
                                                        "已为桌面白泽点亮灵犀，下次唤醒将接续「$title」",
                                                        isLong = true
                                                    )
                                                    is ContinueStarOutcome.Error -> BaizeToast.show(outcome.message)
                                                    else -> {}
                                                }
                                            }
                                        }
                                        "fetchTranscript", "fetch_transcript", "load_transcript" -> {
                                            val starId = obj.optString("starId")
                                            if (starId.isNotBlank()) {
                                                scope.launch {
                                                    val updated = repo.loadStarTranscript(starId)
                                                    pushStarsToWeb(bridgeRef, updated)
                                                }
                                            }
                                        }
                                        "rename_star" -> {
                                            val starId = obj.optString("starId")
                                            val title = obj.optString("title")
                                            scope.launch {
                                                val updated = repo.renameStar(starId, title)
                                                pushStarsToWeb(bridgeRef, updated)
                                                BaizeToast.show("已更新星辰标题")
                                            }
                                        }
                                        "review_color" -> {
                                            val starId = obj.optString("starId")
                                            val color = obj.optString("color", "wenyu")
                                            val emotion = obj.optString("emotion", "he")
                                            val note = obj.optString("note", "")
                                            scope.launch {
                                                val updated = repo.reviewStarColor(starId, color, emotion, note)
                                                pushStarsToWeb(bridgeRef, updated)
                                                BaizeToast.show("已保存心境重评快照")
                                            }
                                        }
                                        "toggle_fav" -> {
                                            val starId = obj.optString("starId")
                                            scope.launch {
                                                val updated = repo.toggleStarFavorite(starId)
                                                pushStarsToWeb(bridgeRef, updated)
                                            }
                                        }
                                        "toggle_archive_sea" -> {
                                            val starId = obj.optString("starId")
                                            scope.launch {
                                                val updated = repo.toggleStarArchiveToSea(starId)
                                                pushStarsToWeb(bridgeRef, updated)
                                                BaizeToast.show("已更新星海归档状态")
                                            }
                                        }
                                        "delete_star" -> {
                                            val starId = obj.optString("starId")
                                            val title = obj.optString("title", "该星辰")
                                            pendingDeleteStar = starId to title
                                        }
                                    }
                                }
                            }
                        }
                        bridgeRef = bridge
                        webViewRef = this
                        addJavascriptInterface(bridge, "BaiZeBridge")

                        webViewClient = object : WebViewClient() {
                            override fun shouldInterceptRequest(
                                view: WebView?,
                                request: WebResourceRequest?
                            ): WebResourceResponse? {
                                val reqUri = request?.url
                                if (reqUri != null &&
                                    reqUri.host == "appassets.baize.local" &&
                                    reqUri.path == "/media"
                                ) {
                                    val rawTarget = reqUri.getQueryParameter("uri")
                                    if (!rawTarget.isNullOrBlank()) {
                                        if (rawTarget.startsWith("/static/", ignoreCase = true) ||
                                            rawTarget.startsWith("http://", ignoreCase = true) ||
                                            rawTarget.startsWith("https://", ignoreCase = true)
                                        ) {
                                            val remoteUrl = BaizeRealtimeClient.resolveServerMediaUrl(rawTarget)
                                            if (!remoteUrl.isNullOrBlank()) {
                                                val remoteResp = runCatching {
                                                    val req = Request.Builder().url(remoteUrl).build()
                                                    ApiClient.okHttpClient.newCall(req).execute()
                                                }.getOrNull()
                                                if (remoteResp != null && remoteResp.isSuccessful) {
                                                    val bodyBytes = runCatching { remoteResp.body?.bytes() }.getOrNull()
                                                    val mime = remoteResp.header("Content-Type")?.substringBefore(";") ?: "image/jpeg"
                                                    remoteResp.close()
                                                    if (bodyBytes != null && bodyBytes.isNotEmpty()) {
                                                        return WebResourceResponse(mime, null, bodyBytes.inputStream())
                                                    }
                                                } else {
                                                    remoteResp?.close()
                                                }
                                            }
                                        }
                                        val parsed = runCatching { Uri.parse(rawTarget) }.getOrNull()
                                        if (parsed != null) {
                                            val mime = ctx.contentResolver.getType(parsed) ?: "image/jpeg"
                                            val stream = runCatching {
                                                when (parsed.scheme?.lowercase()) {
                                                    "content" -> ctx.contentResolver.openInputStream(parsed)
                                                    "file" -> parsed.path?.let { p -> File(p).takeIf { it.exists() }?.inputStream() }
                                                    else -> null
                                                }
                                            }.getOrNull()
                                            if (stream != null) {
                                                return WebResourceResponse(mime, null, stream)
                                            }
                                        }
                                    }
                                }
                                return super.shouldInterceptRequest(view, request)
                            }

                            override fun onPageFinished(view: WebView?, url: String?) {
                                super.onPageFinished(view, url)
                                pushStarsToWeb(bridge)
                            }

                            override fun onReceivedError(
                                view: WebView?,
                                request: WebResourceRequest?,
                                error: WebResourceError?
                            ) {
                                if (request?.isForMainFrame == true) {
                                    webViewFailed = true
                                }
                            }

                            override fun onRenderProcessGone(
                                view: WebView?,
                                detail: RenderProcessGoneDetail?
                            ): Boolean {
                                webViewFailed = true
                                return true
                            }
                        }
                        loadUrl("file:///android_asset/web/starfield/index.html")
                    }
                }
            )
        }

        // 删除星辰确认框（国风玉白毛玻璃弹窗）
        pendingDeleteStar?.let { (starId, title) ->
            BaizeGlassAlertDialog(
                onDismissRequest = { pendingDeleteStar = null },
                title = "删除星辰「$title」？",
                subtitle = "删除后该星辰将不再出现在星图与检索中；若只想暂时隐藏，可优先选择「沉入星海」。",
                confirmText = "确认移除",
                dismissText = "保留",
                isDestructive = true,
                onConfirm = {
                    pendingDeleteStar = null
                    scope.launch {
                        val updated = repo.deleteStar(starId)
                        pushStarsToWeb(bridgeRef, updated)
                        BaizeToast.show("已移除星辰「$title」")
                    }
                }
            )
        }

        BaizeToastWindowHost(bottomOffset = 26.dp)
    }
}

/** WebView 渲染异常/崩溃时的原生 Compose 降级占位页（落实 02-整体架构设计 §8） */
@Composable
private fun StarfieldNativeFallbackView(
    stars: List<StarDto>,
    onRetry: () -> Unit,
    onExit: () -> Unit,
    onContinueStar: (StarDto) -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF0A1D38))
            .padding(horizontal = 28.dp, vertical = 20.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column {
                Text("星野 · 原生兼容视图", color = Color(0xFFF5EFE0), fontFamily = FontFamily.Serif, fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
                Text("星图画布暂不可用，已自动切换为离线星辰目录", color = Color(0xFF98BAD6), fontSize = 12.sp)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onRetry) { Text("重试星图", color = Color(0xFFE5F2FF)) }
                Button(onClick = onExit, colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF47637C))) {
                    Text("返回灵境", color = Color.White, fontSize = 13.sp)
                }
            }
        }
        Spacer(Modifier.height(14.dp))
        LazyColumn(verticalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.weight(1f)) {
            items(stars.filterNot { it.isArchivedToSea }, key = { it.id }) { star ->
                Surface(
                    color = Color(0x22FFFFFF),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.padding(14.dp)
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            val srcLabel = when (star.sourceChannel ?: star.source) {
                                "desk_device", "device", "desk", "hardware", "gateway" -> "桌搭对话"
                                "diary" -> "随心手札"
                                else -> "伴聊对话"
                            }
                            Text(
                                "${star.title} · ${star.starHost ?: ""} · $srcLabel",
                                color = Color(0xFFF5EFE0),
                                fontWeight = FontWeight.Medium,
                                fontSize = 14.5.sp
                            )
                            Spacer(Modifier.height(3.dp))
                            Text(star.summary, color = Color(0xFFC2DAEE), fontSize = 12.5.sp, maxLines = 2)
                        }
                        Spacer(Modifier.width(10.dp))
                        TextButton(onClick = { onContinueStar(star) }) {
                            Text(if (star.sourceChannel == "diary") "回到手札" else "回到对话", color = Color(0xFF8BE3C8), fontSize = 12.5.sp)
                        }
                    }
                }
            }
        }
    }
}
