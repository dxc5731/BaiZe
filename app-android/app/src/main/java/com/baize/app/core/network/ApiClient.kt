package com.baize.app.core.network

import com.baize.app.core.auth.TokenManager
import com.baize.app.data.remote.AuthApi
import com.baize.app.data.remote.ConversationApi
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import java.util.concurrent.TimeUnit

/**
 * 统一网络客户端：
 * - 支持动态切换后端地址（模拟器 10.0.2.2 / 局域网 IP / 云服务器 HTTPS），无需重编译；
 * - 自动注入 JWT Bearer 头，并拦截 401 失效事件；
 * - 共享 OkHttpClient 供 App WebSocket 长连接复用。
 */
object ApiClient {
    @Volatile
    private var currentBaseUrl: String = TokenManager.DEFAULT_BASE_URL

    @Volatile
    private var retrofitInstance: Retrofit? = null

    @Volatile
    private var apiInstance: ConversationApi? = null

    @Volatile
    private var authApiInstance: AuthApi? = null

    val okHttpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .writeTimeout(20, TimeUnit.SECONDS)
        .pingInterval(25, TimeUnit.SECONDS)
        .addInterceptor { chain ->
            val token = TokenManager.get()
            val request = if (token.isNullOrBlank()) {
                chain.request()
            } else {
                chain.request().newBuilder()
                    .header("Authorization", "Bearer $token")
                    .build()
            }
            val response = chain.proceed(request)
            if (response.code == 401 && !token.isNullOrBlank()) {
                TokenManager.notifyUnauthorized()
            }
            response
        }
        .build()

    private fun ensureRetrofit(): Retrofit {
        val desiredUrl = TokenManager.baseUrl()
        val existing = retrofitInstance
        if (existing != null && currentBaseUrl == desiredUrl) {
            return existing
        }
        return synchronized(this) {
            val latestUrl = TokenManager.baseUrl()
            if (retrofitInstance == null || currentBaseUrl != latestUrl) {
                currentBaseUrl = latestUrl
                retrofitInstance = Retrofit.Builder()
                    .baseUrl(latestUrl)
                    .client(okHttpClient)
                    .addConverterFactory(GsonConverterFactory.create())
                    .build()
                apiInstance = retrofitInstance!!.create(ConversationApi::class.java)
                authApiInstance = retrofitInstance!!.create(AuthApi::class.java)
            }
            retrofitInstance!!
        }
    }

    val api: ConversationApi
        get() {
            ensureRetrofit()
            return apiInstance!!
        }

    val authApi: AuthApi
        get() {
            ensureRetrofit()
            return authApiInstance!!
        }

    fun refreshBaseUrl(rawUrl: String): String {
        val normalized = TokenManager.setBaseUrl(rawUrl)
        synchronized(this) {
            retrofitInstance = null
            apiInstance = null
            authApiInstance = null
        }
        ensureRetrofit()
        return normalized
    }

    /** 根据当前 REST Base URL 自动推导 App WebSocket 地址 */
    fun appWsUrl(): String {
        val base = TokenManager.baseUrl().trimEnd('/')
        val wsBase = when {
            base.startsWith("https://") -> "wss://" + base.removePrefix("https://")
            base.startsWith("http://") -> "ws://" + base.removePrefix("http://")
            else -> "ws://$base"
        }
        val token = TokenManager.get().orEmpty()
        return "$wsBase/ws?token=$token"
    }
}
