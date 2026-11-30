package com.baize.app.core.webview

import android.webkit.JavascriptInterface
import android.webkit.WebView

/**
 * Compose 壳与 WebView 特色页之间的通信契约骨架。
 *
 * JS 侧调用 window.BaiZeBridge.postMessage(JSON)，由 WebViewBridge 转发给原生。
 * 详见 design/接口与数据/API契约.md 第五节。
 */
class WebViewBridge(
    private val webView: WebView,
    private val onEvent: (eventName: String, payload: String) -> Unit
) {

    @JavascriptInterface
    fun postMessage(message: String) {
        // 骨架：先原样回调，后续解析 event/payload 并分发到原生逻辑
        onEvent("raw", message)
    }

    fun send(eventName: String, payloadJson: String) {
        val escaped = payloadJson.replace("'", "\\'")
        webView.evaluateJavascript("window.__baize_onNative && window.__baize_onNative('$eventName', '$escaped')", null)
    }
}
