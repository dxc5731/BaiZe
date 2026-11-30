package com.baize.app.data.model

import com.google.gson.annotations.SerializedName

data class ApiResponse<T>(
    @SerializedName("code") val code: Int,
    @SerializedName("data") val data: T?,
    @SerializedName("msg") val msg: String
)

data class CreateSessionRequest(
    @SerializedName("source") val source: String = "app"
)

data class SessionDto(
    @SerializedName("id") val id: String,
    @SerializedName("user_id") val userId: String,
    @SerializedName("source") val source: String,
    @SerializedName("status") val status: String,
    @SerializedName("created_at") val createdAt: String,
    @SerializedName("closed_at") val closedAt: String?
)

data class CloseResult(
    @SerializedName("status") val status: String,
    @SerializedName("star_id") val starId: String?
)

data class UserDto(
    @SerializedName("id") val id: String,
    @SerializedName("phone") val phone: String,
    @SerializedName("nickname") val nickname: String?
)

data class AuthRequest(
    @SerializedName("phone") val phone: String,
    @SerializedName("password") val password: String,
    @SerializedName("nickname") val nickname: String? = null
)

data class AuthResult(
    @SerializedName("token") val token: String,
    @SerializedName("user") val user: UserDto
)

data class SseEvent(
    val event: String,
    val data: String
)
