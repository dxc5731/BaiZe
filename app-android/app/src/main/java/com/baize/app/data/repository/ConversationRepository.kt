package com.baize.app.data.repository

import com.baize.app.core.network.ApiClient
import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.SendMessageRequest
import com.baize.app.data.model.SendMessageResponse
import com.baize.app.data.remote.ConversationApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 对话仓库。
 *
 * 当前阶段为骨架：普通增删改走 Retrofit，流式对话走 FakeSseClient（固定 Mock 文本）。
 * 后续只需替换 SSE 客户端实现，不用动仓库以外逻辑。
 */
class ConversationRepository(private val api: ConversationApi = ApiClient.api) {

    suspend fun createSession(): Map<String, Any> = api.createSession()

    suspend fun currentSession(): Map<String, Any>? = api.currentSession()

    suspend fun getMessages(sessionId: String): List<MessageUi> = api.messages(sessionId)

    suspend fun sendMessage(sessionId: String, content: String): SendMessageResponse {
        return api.sendMessage(sessionId, SendMessageRequest(content))
    }

    suspend fun closeSession(sessionId: String): Map<String, Any> = api.closeSession(sessionId)

    suspend fun stars(): List<MessageUi> = api.stars().map {
        MessageUi(
            id = it.id,
            sessionId = "",
            role = "star",
            content = it.title,
            createdAt = it.createdAt
        )
    }

    /**
     * 模拟 SSE 流式回复（分段吐出）。
     */
    fun streamMockReply(fullText: String): Flow<String> = callbackFlow {
        val chunks = chunkText(fullText, 6)
        try {
            for (chunk in chunks) {
                offer(chunk)
                delay(40)
            }
            close()
        } catch (e: CancellationException) {
            close(e)
        }
    }

    private fun chunkText(text: String, size: Int): List<String> {
        return if (text.isEmpty()) listOf("") else text.chunked(size).map { it.joinToString("") }
    }
}
