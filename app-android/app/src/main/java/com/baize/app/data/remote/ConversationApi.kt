package com.baize.app.data.remote

import com.baize.app.data.model.ApiResponse
import com.baize.app.data.model.CloseResult
import com.baize.app.data.model.CreateSessionRequest
import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.SendMessageRequest
import com.baize.app.data.model.SessionDto
import com.baize.app.data.model.StarUi
import okhttp3.ResponseBody
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Streaming

interface ConversationApi {
    @POST("sessions/")
    suspend fun createSession(@Body body: CreateSessionRequest = CreateSessionRequest()): ApiResponse<SessionDto>

    @GET("sessions/current")
    suspend fun currentSession(): ApiResponse<SessionDto?>

    @GET("sessions/{sessionId}/messages")
    suspend fun messages(@Path("sessionId") sessionId: String): ApiResponse<List<MessageUi>>

    @Streaming
    @POST("sessions/{sessionId}/messages")
    suspend fun sendMessageStream(
        @Path("sessionId") sessionId: String,
        @Body body: SendMessageRequest
    ): ResponseBody

    @POST("sessions/{sessionId}/close")
    suspend fun closeSession(@Path("sessionId") sessionId: String): ApiResponse<CloseResult>

    @GET("stars")
    suspend fun stars(): ApiResponse<List<StarUi>>
}
