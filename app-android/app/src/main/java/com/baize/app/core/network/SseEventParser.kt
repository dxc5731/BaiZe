package com.baize.app.core.network

import org.json.JSONObject

sealed class ParsedSseEvent {
    data class MessageStart(val messageId: String?) : ParsedSseEvent()
    data class ExpressionHint(val expression: String, val emotionTag: String?) : ParsedSseEvent()
    data class TextDelta(val text: String) : ParsedSseEvent()
    data class ResponseMeta(
        val expression: String?,
        val actionCardId: String?,
        val isSafetyAlert: Boolean,
        val fiveToneCode: String?
    ) : ParsedSseEvent()
    data class MessageEnd(val assistantMessageId: String?) : ParsedSseEvent()
    data class Error(val code: String, val message: String) : ParsedSseEvent()
}

/**
 * 标准 SSE 流帧解析器（纯 Kotlin 无 Android 依赖，便于 JVM 单元测试）。
 * 支持 event: / data: 多行拼装与空行派发，覆盖 API 契约全部 5 类对话流事件。
 */
class SseFrameAccumulator {
    private var currentEvent: String = ""
    private val currentData = StringBuilder()

    fun feedLine(line: String): ParsedSseEvent? {
        return when {
            line.startsWith(":") -> null // SSE 注释心跳行
            line.startsWith("event:") -> {
                currentEvent = line.removePrefix("event:").trim()
                null
            }
            line.startsWith("data:") -> {
                if (currentData.isNotEmpty()) currentData.append('\n')
                currentData.append(line.removePrefix("data:").trim())
                null
            }
            line.isBlank() -> flush()
            else -> null
        }
    }

    fun flush(): ParsedSseEvent? {
        if (currentData.isEmpty()) {
            currentEvent = ""
            return null
        }
        val eventName = currentEvent.ifBlank { "message" }
        val payload = currentData.toString()
        currentEvent = ""
        currentData.setLength(0)
        return parseEvent(eventName, payload)
    }

    companion object {
        fun parseEvent(eventName: String, payloadStr: String): ParsedSseEvent? {
            val json = runCatching { JSONObject(payloadStr) }.getOrNull() ?: return null
            return when (eventName) {
                "message_start" -> ParsedSseEvent.MessageStart(
                    messageId = json.optString("assistant_message_id")
                        .ifBlank { json.optString("message_id") }
                        .ifBlank { null }
                )
                "expression_hint" -> {
                    val expr = json.optString("expression").ifBlank { null }
                    val emo = json.optString("emotion_tag").ifBlank { null }
                    if (expr == null) null else ParsedSseEvent.ExpressionHint(expr, emo)
                }
                "text_delta" -> {
                    val text = json.optString("text", "")
                    if (text.isEmpty()) null else ParsedSseEvent.TextDelta(text)
                }
                "response_meta" -> {
                    val expr = json.optString("expression").ifBlank { null }
                    val cardId = listOf("action_card_id", "action_card_code").firstNotNullOfOrNull { key ->
                        if (json.isNull(key)) null else json.optString(key).trim().ifBlank { null }
                    }
                    val safety = json.optBoolean("safety_intercepted", false) ||
                        json.optBoolean("is_safety_alert", false) ||
                        json.optBoolean("safety_flag", false) ||
                        json.optString("risk_level").equals("red_flag", ignoreCase = true)
                    val tone = if (json.isNull("five_tone_code")) null else json.optString("five_tone_code").ifBlank { null }
                    ParsedSseEvent.ResponseMeta(expr, cardId, safety, tone)
                }
                "message_end" -> ParsedSseEvent.MessageEnd(
                    assistantMessageId = json.optString("assistant_message_id").ifBlank { null }
                )
                "error" -> ParsedSseEvent.Error(
                    code = json.optString("code", "stream_error"),
                    message = json.optString("message", "回复生成中断，请稍后重试")
                )
                else -> null
            }
        }
    }
}

/**
 * M09 红旗高危症状前置检测（规则兜底 + 服务端双重防线）。
 */
object RedFlagDetector {
    private val crisisKeywords = listOf(
        "不想活", "自杀", "轻生", "自残", "割腕", "结束生命", "跳楼", "活不下去",
        "胸痛冷汗", "左肩放射痛", "呼吸困难", "喘不上气", "突发剧烈头痛", "剧烈头痛", "意识模糊"
    )

    fun isRedFlag(text: String): Boolean {
        val normalized = text.replace("\\s+".toRegex(), "")
        return crisisKeywords.any { normalized.contains(it) }
    }
}
