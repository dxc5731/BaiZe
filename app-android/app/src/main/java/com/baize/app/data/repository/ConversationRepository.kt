package com.baize.app.data.repository

import com.baize.app.core.network.ApiClient
import com.baize.app.data.model.CloseResult
import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.SendMessageRequest
import com.baize.app.data.model.SessionDto
import com.baize.app.data.model.SseEvent
import com.baize.app.data.model.StarUi
import com.baize.app.data.remote.ConversationApi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import okhttp3.ResponseBody

/**
 * 对话仓库。
 *
 * 当前阶段为骨架：普通 REST 走 Retrofit（带 JWT 拦截器），流式对话走 `sendMessageStream` 的 SSE 解析；
 * `streamMockReply` 保留供界面先行联调，后续替换为真实 SSE 即可。
 */
class ConversationRepository(private val api: ConversationApi = ApiClient.api) {

    suspend fun createSession(): SessionDto {
        return api.createSession().data ?: error("createSession 返回为空")
    }

    suspend fun currentSession(): SessionDto? {
        return api.currentSession().data
    }

    suspend fun getMessages(sessionId: String): List<MessageUi> {
        return api.messages(sessionId).data ?: emptyList()
    }

    suspend fun closeSession(sessionId: String): CloseResult {
        return api.closeSession(sessionId).data ?: error("closeSession 返回为空")
    }

    suspend fun stars(): List<StarUi> {
        return api.stars().data ?: emptyList()
    }

    /**
     * 真实后端 SSE 流：逐行读取 event/data，聚合成 SseEvent。
     * 需在后端接入统一响应包装与 SSE 后使用；当前 SpiritScreen 先用 streamMockReply。
     */
    fun streamMessage(sessionId: String, content: String): Flow<SseEvent> = flow {
        val body: ResponseBody = api.sendMessageStream(sessionId, SendMessageRequest(content))
        val source = body.source()
        var currentEvent = ""
        val currentData = StringBuilder()
        try {
            while (!source.exhausted()) {
                val line = source.readUtf8LineStrict()
                when {
                    line.startsWith("event:") -> currentEvent = line.removePrefix("event:").trim()
                    line.startsWith("data:") -> currentData.append(line.removePrefix("data:").trim())
                    line.isBlank() -> {
                        if (currentData.isNotEmpty()) {
                            emit(SseEvent(currentEvent, currentData.toString()))
                            currentData.setLength(0)
                        }
                        currentEvent = ""
                    }
                }
            }
            emit(SseEvent("done", ""))
        } finally {
            source.close()
        }
    }.flowOn(kotlinx.coroutines.Dispatchers.IO)

    /**
     * 模拟 SSE 流式回复（分段吐出）。
     */
    fun streamMockReply(fullText: String): Flow<String> = callbackFlow {
        val chunks = chunkText(fullText, 6)
        try {
            for (chunk in chunks) {
                send(chunk)
                delay(40)
            }
            close()
        } catch (e: CancellationException) {
            close(e)
        }
    }

    private fun chunkText(text: String, size: Int): List<String> {
        return when {
            text.isEmpty() -> listOf("")
            else -> text.chunked(size)
        }
    }
}
