package com.baize.app.data.model

import com.google.gson.annotations.SerializedName

data class MessageUi(
    @SerializedName("id") val id: String,
    @SerializedName("session_id") val sessionId: String,
    @SerializedName("role") val role: String, // user | assistant | safety
    @SerializedName("content") val content: String,
    @SerializedName("created_at") val createdAt: String,
    val expression: String = "calm", // calm | happy | empathetic | proud | thinking | sleepy
    val actionCard: ActionCardDto? = null,
    val feedbackState: String? = null, // done | skipped | better
    val imageUris: List<String> = emptyList(),
    val isSafetyAlert: Boolean = false,
    val sendStatus: String = "sent" // sending | sent | failed_offline
)

data class SendMessageRequest(
    @SerializedName("content") val content: String,
    @SerializedName("attachments") val attachments: List<String>? = null,
    @SerializedName("trigger_source") val triggerSource: String? = null,
    @SerializedName("is_guest") val isGuest: Boolean = false,
    @SerializedName("speaker_context") val speakerContext: SpeakerContextDto? = null,
    @SerializedName("multimodal") val multimodal: Map<String, Any>? = null
)

// 兼容旧引用别名
typealias StarUi = StarDto
