package com.baize.app.data.model

import com.google.gson.annotations.SerializedName

data class MessageUi(
    @SerializedName("id") val id: String,
    @SerializedName("session_id") val sessionId: String,
    @SerializedName("role") val role: String,
    @SerializedName("content") val content: String,
    @SerializedName("created_at") val createdAt: String
)

data class SendMessageRequest(
    @SerializedName("content") val content: String
)

data class StarUi(
    @SerializedName("id") val id: String,
    @SerializedName("title") val title: String,
    @SerializedName("summary") val summary: String,
    @SerializedName("color") val color: String?,
    @SerializedName("created_at") val createdAt: String
)
