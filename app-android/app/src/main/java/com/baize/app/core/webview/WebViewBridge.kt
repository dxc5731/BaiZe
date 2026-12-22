package com.baize.app.core.webview

import android.os.Handler
import android.os.Looper
import android.webkit.JavascriptInterface
import android.webkit.WebView
import org.json.JSONObject

/**
 * Compose 壳与 WebView 特色页（星野观星馆、识人卷长卷）之间的标准 6 事件通信桥接。
 *
 * 壳 -> Web：setStarData / setUserConfig / setDeviceStatus
 * Web -> 壳：onUserAction / requestNativeFeature / navigateBack
 */
class WebViewBridge(
    private val webView: WebView,
    private val onEvent: (eventName: String, payloadJson: String) -> Unit
) {
    private val mainHandler = Handler(Looper.getMainLooper())

    @JavascriptInterface
    fun postMessage(rawJson: String) {
        mainHandler.post {
            try {
                val obj = JSONObject(rawJson)
                val event = obj.optString("event", "raw")
                val payload = obj.opt("payload")?.toString() ?: rawJson
                onEvent(event, payload)
            } catch (_: Exception) {
                onEvent("raw", rawJson)
            }
        }
    }

    fun send(eventName: String, payloadJson: String) {
        mainHandler.post {
            val escaped = JSONObject.quote(payloadJson)
            val js = "window.__baize_onNative && window.__baize_onNative('$eventName', JSON.parse($escaped));"
            webView.evaluateJavascript(js, null)
        }
    }

    fun setStarData(starsArrayJson: String) = send("setStarData", starsArrayJson)
    fun setUserConfig(configJson: String) = send("setUserConfig", configJson)
    fun setDeviceStatus(statusJson: String) = send("setDeviceStatus", statusJson)
}
