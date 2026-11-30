package com.baize.app.core.network

import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import com.baize.app.data.remote.ConversationApi

object ApiClient {
    private const val BASE_URL = "http://10.0.2.2:8000/api/v1/" // Android 模拟器访问本地后端

    private val okHttpClient = OkHttpClient.Builder().build()

    private val retrofit = Retrofit.Builder()
        .baseUrl(BASE_URL)
        .client(okHttpClient)
        .addConverterFactory(GsonConverterFactory.create())
        .build()

    val api: ConversationApi by lazy { retrofit.create(ConversationApi::class.java) }
}
