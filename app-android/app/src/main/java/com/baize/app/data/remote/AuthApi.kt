package com.baize.app.data.remote

import com.baize.app.data.model.ApiResponse
import com.baize.app.data.model.AuthRequest
import com.baize.app.data.model.AuthResult
import com.baize.app.data.model.LoginRequestDto
import com.baize.app.data.model.UserSampleDto
import com.baize.app.data.model.UserSampleUpdateRequest
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT

interface AuthApi {
    @POST("auth/register")
    suspend fun register(@Body body: AuthRequest): ApiResponse<AuthResult>

    @POST("auth/login")
    suspend fun login(@Body body: AuthRequest): ApiResponse<AuthResult>

    @POST("auth/login")
    suspend fun loginClean(@Body body: LoginRequestDto): ApiResponse<AuthResult>

    @GET("users/me/samples")
    suspend fun getUserSamples(): ApiResponse<UserSampleDto>

    @PUT("users/me/samples")
    suspend fun updateUserSamples(@Body body: UserSampleUpdateRequest): ApiResponse<UserSampleDto>
}
