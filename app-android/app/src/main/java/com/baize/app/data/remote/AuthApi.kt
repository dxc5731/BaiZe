package com.baize.app.data.remote

import com.baize.app.data.model.ApiResponse
import com.baize.app.data.model.AuthRequest
import com.baize.app.data.model.AuthResult
import retrofit2.http.Body
import retrofit2.http.POST

interface AuthApi {
    @POST("auth/register")
    suspend fun register(@Body body: AuthRequest): ApiResponse<AuthResult>

    @POST("auth/login")
    suspend fun login(@Body body: AuthRequest): ApiResponse<AuthResult>
}
