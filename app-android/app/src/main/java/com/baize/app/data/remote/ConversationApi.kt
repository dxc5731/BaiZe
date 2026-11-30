package com.baize.app.data.remote

import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.SendMessageRequest
import com.baize.app.data.model.SendMessageResponse
import com.baize.app.data.model.StarUi
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

interface ConversationApi {
    @POST("api/v1/sessions/")
    suspend fun createSession(): Map<String, Any>

    @GET("api/v1/sessions/current")
    suspend fun currentSession(): Map<String, Any>?

    @GET("api/v1/sessions/{sessionId}/messages")
    suspend fun messages(@Path("sessionId") sessionId: String): List<MessageUi>

    @POST("api/v1/sessions/{sessionId}/messages")
    suspend fun sendMessage(
        @Path("sessionId") sessionId: String,
        @Body body: SendMessageRequest
    ): SendMessageResponse

    @POST("api/v1/sessions/{sessionId}/close")
    suspend fun closeSession(@Path("sessionId") sessionId: String): Map<String, Any>

    @GET("api/v1/stars")
    suspend fun stars(): List<StarUi>
}
