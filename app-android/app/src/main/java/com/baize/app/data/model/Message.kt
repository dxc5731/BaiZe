package com.baize.app.data.model

data class MessageUi(
    val id: String,
    val sessionId: String,
    val role: String,
    val content: String,
    val createdAt: Long
)

data class SendMessageRequest(val content: String)

data class SendMessageResponse(
    val sessionId: String,
    val messageId: String
)

data class StarUi(
    val id: String,
    val title: String,
    val summary: String,
    val color: String?,
    val createdAt: Long
)
