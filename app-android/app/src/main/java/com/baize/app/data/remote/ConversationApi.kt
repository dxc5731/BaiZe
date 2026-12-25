package com.baize.app.data.remote

import com.baize.app.data.model.*
import com.google.gson.JsonElement
import okhttp3.MultipartBody
import okhttp3.RequestBody
import okhttp3.ResponseBody
import retrofit2.http.*

interface ConversationApi {
    // 会话与消息
    @POST("sessions/")
    suspend fun createSession(@Body body: SessionCreateRequest = SessionCreateRequest()): ApiResponse<SessionDto>

    @POST("sessions")
    suspend fun createSessionNoSlash(@Body body: SessionCreateRequest = SessionCreateRequest()): ApiResponse<SessionDto>

    @GET("sessions/current")
    suspend fun currentSession(): ApiResponse<SessionDto?>

    @GET("sessions/{sessionId}")
    suspend fun getSession(@Path("sessionId") sessionId: String): ApiResponse<SessionDto>

    @GET("sessions/{sessionId}/messages")
    suspend fun messages(@Path("sessionId") sessionId: String): ApiResponse<List<MessageUi>>

    @GET("sessions/{sessionId}/messages")
    suspend fun sessionMessages(@Path("sessionId") sessionId: String): ApiResponse<List<SessionMessageDto>>

    @Streaming
    @POST("sessions/{sessionId}/messages")
    suspend fun sendMessageStream(
        @Path("sessionId") sessionId: String,
        @Body body: SendMessageRequest
    ): ResponseBody

    @POST("sessions/{sessionId}/close")
    suspend fun closeSession(@Path("sessionId") sessionId: String): ApiResponse<CloseResult>

    // 星与星图（严格对齐 backend/app/api/v1/stars.py 查询参数，同时兼容数组与分页对象包装）
    @GET("stars")
    suspend fun stars(
        @Query("four_symbol") fourSymbol: String? = null,
        @Query("color") color: String? = null,
        @Query("emotion_type") emotionType: String? = null,
        @Query("scene_tag") sceneTag: String? = null,
        @Query("is_favorite") isFavorite: Boolean? = null,
        @Query("is_archived_to_sea") isArchivedToSea: Boolean? = null,
        @Query("keyword") keyword: String? = null,
        @Query("limit") limit: Int? = 200,
        @Query("offset") offset: Int? = 0,
        @Query("order") order: String? = "desc"
    ): ApiResponse<List<StarDto>>

    @GET("stars")
    suspend fun starsCompat(
        @Query("four_symbol") fourSymbol: String? = null,
        @Query("color") color: String? = null,
        @Query("emotion_type") emotionType: String? = null,
        @Query("scene_tag") sceneTag: String? = null,
        @Query("is_favorite") isFavorite: Boolean? = null,
        @Query("is_archived_to_sea") isArchivedToSea: Boolean? = null,
        @Query("keyword") keyword: String? = null,
        @Query("limit") limit: Int? = 200,
        @Query("offset") offset: Int? = 0,
        @Query("order") order: String? = "desc"
    ): ApiResponse<JsonElement>

    @GET("stars/{starId}")
    suspend fun getStar(@Path("starId") starId: String): ApiResponse<StarDto>

    @GET("stars/{starId}/reviews")
    suspend fun starReviews(@Path("starId") starId: String): ApiResponse<List<StarReviewDto>>

    @PATCH("stars/{starId}")
    suspend fun patchStar(
        @Path("starId") starId: String,
        @Body body: StarPatchRequest
    ): ApiResponse<StarDto>

    @DELETE("stars/{starId}")
    suspend fun deleteStar(@Path("starId") starId: String): ApiResponse<Map<String, Any>>

    @POST("stars/{starId}/reviews")
    suspend fun reviewStar(
        @Path("starId") starId: String,
        @Body body: StarReviewRequest
    ): ApiResponse<StarReviewResultDto>

    @POST("stars/{starId}/continue")
    suspend fun continueFromStar(
        @Path("starId") starId: String,
        @Body body: StarContinueRequest
    ): ApiResponse<StarContinueResultDto>

    @POST("photos/diaries/{diaryId}")
    suspend fun analyzeDiaryPhotos(@Path("diaryId") diaryId: String): ApiResponse<DiaryPhotoAnalysisDto>

    @GET("memories/timelines")
    suspend fun memoryTimelines(): ApiResponse<List<MemoryTimelineDto>>

    // 长期记忆
    @GET("memories")
    suspend fun memories(
        @Query("type") type: String? = null,
        @Query("status") status: String? = "active"
    ): ApiResponse<List<MemoryDto>>

    @POST("memories")
    suspend fun createMemory(@Body body: MemoryCreateRequest): ApiResponse<MemoryDto>

    @PATCH("memories/{memoryId}")
    suspend fun patchMemory(
        @Path("memoryId") memoryId: String,
        @Body body: MemoryPatchRequest
    ): ApiResponse<MemoryDto>

    @DELETE("memories/{memoryId}")
    suspend fun deleteMemory(@Path("memoryId") memoryId: String): ApiResponse<Map<String, Any>>

    // 动作卡与反馈
    @GET("actions")
    suspend fun actions(
        @Query("category") category: String? = null,
        @Query("state_label") stateLabel: String? = null,
        @Query("risk_level") riskLevel: String? = null
    ): ApiResponse<List<ActionCardDto>>

    @POST("actions/{actionId}/feedback")
    suspend fun submitActionFeedback(
        @Path("actionId") actionId: String,
        @Body body: ActionFeedbackRequest
    ): ApiResponse<Map<String, Any>>

    // 用户配置（对齐后端实际 /configs，保留 /config、/configs/me 兜底回退）
    @GET("configs")
    suspend fun getConfig(): ApiResponse<UserConfigDto>

    @GET("configs")
    suspend fun getConfigSafe(): ApiResponse<RemoteUserConfigDto>

    @GET("config")
    suspend fun getConfigLegacy(): ApiResponse<RemoteUserConfigDto>

    @GET("configs/me")
    suspend fun getConfigMe(): ApiResponse<RemoteUserConfigDto>

    @PUT("configs")
    suspend fun updateConfig(@Body body: UserConfigUpdateRequest): ApiResponse<UserConfigDto>

    @PUT("config")
    suspend fun updateConfigLegacy(@Body body: UserConfigUpdateRequest): ApiResponse<RemoteUserConfigDto>

    @PUT("configs/me")
    suspend fun updateConfigMe(@Body body: UserConfigUpdateRequest): ApiResponse<RemoteUserConfigDto>

    // 认主底库样本同步（GET/PUT /api/v1/users/me/samples）
    @GET("users/me/samples")
    suspend fun getUserSamples(): ApiResponse<UserSampleDto>

    @PUT("users/me/samples")
    suspend fun updateUserSamples(@Body body: UserSampleUpdateRequest): ApiResponse<UserSampleDto>

    // 设备管理、在线态、下行指令与桌搭实景镜头抓拍（路径参数统一为硬件 device_id）
    @GET("devices")
    suspend fun devices(): ApiResponse<List<DeviceDto>>

    @GET("devices/{deviceId}")
    suspend fun getDeviceDetail(@Path("deviceId") deviceId: String): ApiResponse<DeviceDetailDto>

    @PUT("devices/{deviceId}/primary-user")
    suspend fun updateDevicePrimaryUser(
        @Path("deviceId") deviceId: String,
        @Body body: DevicePrimaryUserUpdateRequest
    ): ApiResponse<DeviceDetailDto>

    @GET("devices/{deviceId}/online")
    suspend fun getDeviceOnline(@Path("deviceId") deviceId: String): ApiResponse<DeviceOnlineResultDto>

    @POST("device-commands/{deviceId}")
    suspend fun sendDeviceCommand(
        @Path("deviceId") deviceId: String,
        @Body body: DeviceCommandRequest
    ): ApiResponse<DeviceCommandResultDto>

    @POST("devices/{deviceId}/snapshot")
    suspend fun requestDeviceSnapshot(@Path("deviceId") deviceId: String): ApiResponse<DeviceSnapshotDto>

    @GET("devices/{deviceId}/snapshot")
    suspend fun getDeviceSnapshot(@Path("deviceId") deviceId: String): ApiResponse<DeviceSnapshotDto>

    @POST("devices/bind")
    suspend fun bindDevice(@Body body: DeviceBindRequest): ApiResponse<DeviceBindResultDto>

    @POST("devices/{deviceId}/unbind")
    suspend fun unbindDevice(@Path("deviceId") deviceId: String): ApiResponse<Map<String, Any>>

    @DELETE("devices/{deviceId}/bind")
    suspend fun deleteDeviceBind(@Path("deviceId") deviceId: String): ApiResponse<Map<String, Any>>

    // 五音伴眠真机遥控（GET /api/v1/audio/tracks + POST /api/v1/devices/{device_id}/audio）
    @GET("audio/tracks")
    suspend fun getAudioTracks(): ApiResponse<List<AudioTrackDto>>

    @POST("devices/{deviceId}/audio")
    suspend fun controlDeviceAudio(
        @Path("deviceId") deviceId: String,
        @Body body: DeviceAudioRequest
    ): ApiResponse<DeviceAudioResultDto>

    // 提醒待办（GET/POST /reminders、PATCH /reminders/{id}、POST /reminders/{id}/cancel、PATCH /reminders/{id}/status）
    @GET("reminders")
    suspend fun reminders(@Query("status") status: String? = null): ApiResponse<List<ReminderDto>>

    @POST("reminders")
    suspend fun createReminder(@Body body: ReminderCreateRequest): ApiResponse<ReminderDto>

    @PATCH("reminders/{reminderId}")
    suspend fun updateReminder(
        @Path("reminderId") reminderId: String,
        @Body body: ReminderUpdateRequest
    ): ApiResponse<ReminderDto>

    @POST("reminders/{reminderId}/cancel")
    suspend fun cancelReminder(@Path("reminderId") reminderId: String): ApiResponse<Map<String, Any>>

    @PATCH("reminders/{reminderId}/status")
    suspend fun updateReminderStatus(
        @Path("reminderId") reminderId: String,
        @Body body: ReminderStatusPatch
    ): ApiResponse<ReminderDto>

    // 文件上传（图片 / 声纹录音 / 报告统一入口）
    @Multipart
    @POST("uploads")
    suspend fun uploadFile(
        @Part file: MultipartBody.Part,
        @Part("kind") kind: RequestBody
    ): ApiResponse<UploadResultDto>

    // 后端语音识别（AudioRecord + VAD 录制的 16kHz WAV -> 中文文字 + 情绪 + 声纹核验）
    @Multipart
    @POST("asr/transcribe")
    suspend fun transcribeAudio(
        @Part file: MultipartBody.Part,
        @Part("language") language: RequestBody
    ): ApiResponse<AsrTranscribeResultDto>

    // 主人声纹认主管理（GET status / POST enroll / POST verify / PATCH settings / DELETE）
    @GET("voiceprint/status")
    suspend fun getVoiceprintStatus(): ApiResponse<VoiceprintStatusDto>

    @Multipart
    @POST("voiceprint/enroll")
    suspend fun enrollVoiceprint(
        @Part file: MultipartBody.Part,
        @Part("reset") reset: RequestBody,
        @Part("display_name") displayName: RequestBody? = null
    ): ApiResponse<VoiceprintEnrollResultDto>

    @Multipart
    @POST("voiceprint/verify")
    suspend fun verifyVoiceprint(
        @Part file: MultipartBody.Part
    ): ApiResponse<SpeakerMatchDto>

    @PATCH("voiceprint/settings")
    suspend fun updateVoiceprintSettings(
        @Body body: VoiceprintSettingsRequest
    ): ApiResponse<VoiceprintStatusDto>

    @DELETE("voiceprint")
    suspend fun deleteVoiceprint(): ApiResponse<VoiceprintStatusDto>

    // 每日白泽灵签（真实后端 GET /api/v1/fortunes/today）
    @GET("fortunes/today")
    suspend fun fetchDailyLot(): ApiResponse<DailyLotDto>

    @GET("daily-lot")
    suspend fun fetchDailyLotLegacy(): ApiResponse<DailyLotDto>

    // ==================== 多模态手札、用户身心画像（WF3）与周期报告（WF6）正式契约接口 ====================
    @POST("diaries")
    suspend fun syncMultimodalDiary(@Body body: DiarySyncRequest): ApiResponse<StarDto>

    @POST("wearables/snapshot")
    suspend fun syncWearableSnapshot(@Body body: WearableHealthSnapshotDto): ApiResponse<HealthResponseDto>

    @GET("users/me/profile")
    suspend fun fetchPortraitProfile(): ApiResponse<RemoteProfileDto>

    @POST("users/me/profile")
    suspend fun triggerPortraitProfile(@Body body: ProfileTriggerRequest): ApiResponse<ProfileTriggerResponseDto>

    @POST("reports")
    suspend fun createReport(@Body body: ReportCreateRequestDto): ApiResponse<ReportOutDto>

    @GET("reports")
    suspend fun listReports(
        @Query("period_start") periodStart: String? = null,
        @Query("period_end") periodEnd: String? = null,
        @Query("style") style: String? = null,
        @Query("limit") limit: Int? = 20
    ): ApiResponse<List<ReportListItemDto>>

    @GET("reports/{reportId}")
    suspend fun getReport(@Path("reportId") reportId: String): ApiResponse<ReportOutDto>
}
