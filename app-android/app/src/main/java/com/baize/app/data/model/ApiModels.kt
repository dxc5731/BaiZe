package com.baize.app.data.model

import com.google.gson.JsonElement
import com.google.gson.annotations.SerializedName

data class ApiResponse<T>(
    @SerializedName("code") val code: Int = 0,
    @SerializedName("data") val data: T? = null,
    @SerializedName("msg") val msg: String = ""
)

// ==================== 认证 ====================
data class AuthRequest(
    @SerializedName("phone") val phone: String,
    @SerializedName("password") val password: String,
    @SerializedName("nickname") val nickname: String? = null
)

data class UserDto(
    @SerializedName("id") val id: String,
    @SerializedName("phone") val phone: String,
    @SerializedName("nickname") val nickname: String?,
    @SerializedName("avatar_url") val avatarUrl: String? = null
)

data class AuthResult(
    @SerializedName("token") val token: String,
    @SerializedName("user") val user: UserDto
)

data class LoginRequestDto(
    @SerializedName("phone") val phone: String,
    @SerializedName("password") val password: String
)

// ==================== 认主底库样本同步（GET/PUT /api/v1/users/me/samples） ====================
data class UserSampleDto(
    @SerializedName("face_image_url") val faceImageUrl: String? = null,
    @SerializedName("voiceprint_url") val voiceprintUrl: String? = null
)

data class UserSampleUpdateRequest(
    @SerializedName("face_image_url") val faceImageUrl: String? = null,
    @SerializedName("voiceprint_url") val voiceprintUrl: String? = null
)

// ==================== 会话与消息 ====================
data class SessionCreateRequest(
    @SerializedName("source") val source: String = "app"
)

data class SessionDto(
    @SerializedName("id") val id: String,
    @SerializedName("user_id") val userId: String,
    @SerializedName("source") val source: String,
    @SerializedName("status") val status: String,
    @SerializedName("created_at") val createdAt: String,
    @SerializedName("closed_at") val closedAt: String? = null,
    @SerializedName("device_id") val deviceId: String? = null,
    @SerializedName("source_star_id") val sourceStarId: String? = null
)

data class CloseResult(
    @SerializedName("status") val status: String? = "closed",
    @SerializedName("archived") val archived: Boolean? = null,
    @SerializedName("star_id") val starId: String? = null,
    @SerializedName("star") val star: StarDto? = null,
    @SerializedName("reason") val reason: String? = null
)

/**
 * 完整映射后端 GET /api/v1/sessions/{sessionId}/messages（含桌搭/App 上传的 attachments 图片列表与情绪标签）
 */
data class SessionMessageDto(
    @SerializedName("id") val id: String,
    @SerializedName("session_id") val sessionId: String = "",
    @SerializedName("user_id") val userId: String? = null,
    @SerializedName("role") val role: String,
    @SerializedName(value = "content", alternate = ["text"]) val content: String = "",
    @SerializedName(value = "created_at", alternate = ["timestamp", "occurred_at"]) val createdAt: String = "",
    @SerializedName(value = "attachments", alternate = ["image_urls", "image_uris", "images", "scene_images"])
    val attachments: List<String>? = null,
    @SerializedName("emotion_tag") val emotionTag: String? = null,
    @SerializedName("expression") val expression: String? = null,
    @SerializedName("action_card_id") val actionCardId: String? = null,
    @SerializedName(value = "source", alternate = ["source_channel", "trigger_source"]) val source: String? = null
)

data class SseEvent(
    val event: String,
    val data: String
)

/**
 * 多会话历史侧栏元数据（1:1 对齐 ChatGPT / Gemini / 豆包 / DeepSeek 历史会话管理 + 后端 Session/Star 双向映射）
 */
data class ChatConversationMetaDto(
    val id: String,
    val remoteSessionId: String? = null,
    val title: String,
    val preview: String = "",
    val createdAt: String,
    val updatedAt: String,
    val isCondensed: Boolean = false,
    val starId: String? = null,
    val starHost: String? = null
)

/**
 * 对话驱动动态生成的「中医」三分类卡片模型（动作推荐 / 饮品推荐 / 中医科普）：
 * - feedbackVote: "up"(有用 -> 对应后端 better) | "down"(没用 -> 对应后端 skipped) | null(未操作/没做)
 */
data class TcmGuidanceItemDto(
    val id: String,
    val actionCardIdOrCode: String? = null,
    val tabCategory: String, // "action" | "drink" | "lore"
    val title: String,
    val tagText: String,
    val body: String,
    val noteText: String? = null,
    val feedbackVote: String? = null, // "up" | "down" | null
    val hasFiveToneEntry: Boolean = false,
    val hasWellnessArticleEntry: Boolean = false
)

// ==================== 多模态生活手札（M04-02 手写/随记生成星 + 多模态记忆沉淀） ====================
data class DiaryMediaItem(
    @SerializedName("id") val id: String,
    @SerializedName("kind") val kind: String, // image | audio | video
    @SerializedName("local_uri") val localUri: String,
    @SerializedName("remote_url") val remoteUrl: String? = null,
    @SerializedName("duration_sec") val durationSec: Int = 0,
    @SerializedName("caption") val caption: String? = null
)

data class DiaryChecklistItem(
    @SerializedName("id") val id: String,
    @SerializedName("text") val text: String,
    @SerializedName("done") val done: Boolean = false
)

data class ExtractedMemoryCandidate(
    @SerializedName("id") val id: String,
    @SerializedName("type") val type: String, // ongoing_goal | repeated_event | explicit_preference | ongoing_stress
    @SerializedName("content") val content: String,
    @SerializedName("source_label") val sourceLabel: String = "手札多模态提取 · 待确认",
    @SerializedName("confirmed") val confirmed: Boolean = false
)

data class DiaryEntryDto(
    @SerializedName("id") val id: String,
    @SerializedName("title") val title: String,
    @SerializedName("body") val body: String,
    @SerializedName("mood_emoji") val moodEmoji: String = "😌",
    @SerializedName("mood_label") val moodLabel: String = "平和·温玉",
    @SerializedName("color") val color: String = "wenyu",
    @SerializedName("emotion_type") val emotionType: String = "he",
    @SerializedName("paper_theme") val paperTheme: String = "xuan_warm", // pure_white | xuan_warm | tea_green
    @SerializedName("tags") val tags: List<String> = emptyList(),
    @SerializedName("checklist") val checklist: List<DiaryChecklistItem> = emptyList(),
    @SerializedName("media_items") val mediaItems: List<DiaryMediaItem> = emptyList(),
    @SerializedName("star_id") val starId: String? = null,
    @SerializedName("archive_request_id") val archiveRequestId: String? = null,
    @SerializedName("star_host") val starHost: String? = null,
    @SerializedName("extracted_memories") val extractedMemories: List<ExtractedMemoryCandidate> = emptyList(),
    @SerializedName("created_at") val createdAt: String,
    @SerializedName("updated_at") val updatedAt: String
)

/**
 * 面向 A/B 队友交接的多模态手札标准上报载荷（优先复用冻结的 /uploads + /sessions + /stars，
 * 同时预留独立 POST /diaries 语义契约供后端多模态 OCR/CV/ASR 工作流无缝挂载）。
 */
data class DiarySyncRequest(
    @SerializedName("client_diary_id") val clientDiaryId: String,
    @SerializedName("title") val title: String,
    @SerializedName("content") val content: String,
    @SerializedName("mood_color") val moodColor: String,
    @SerializedName("emotion_type") val emotionType: String,
    @SerializedName("tags") val tags: List<String>,
    @SerializedName("media_urls") val mediaUrls: List<String>,
    @SerializedName("condense_to_star") val condenseToStar: Boolean = true
)

// ==================== 星与星图 ====================
data class StarDto(
    @SerializedName("id") val id: String,
    @SerializedName("user_id") val userId: String = "demo",
    @SerializedName("session_id") val sessionId: String? = null,
    @SerializedName("title") val title: String,
    @SerializedName("summary") val summary: String,
    @SerializedName("four_symbol") val fourSymbol: String? = null,
    @SerializedName(value = "star_host", alternate = ["mansion", "constellation"]) val starHost: String? = null,
    @SerializedName(value = "color", alternate = ["star_color", "mood_color"]) val color: String? = null,
    @SerializedName(value = "emotion_type", alternate = ["emotion", "five_emotion"]) val emotionType: String? = null,
    @SerializedName("scene_tag") val sceneTag: String? = null,
    @SerializedName("tags") val tags: List<String>? = emptyList(),
    @SerializedName("star_time") val starTime: String? = null,
    @SerializedName("is_favorite") val isFavorite: Boolean = false,
    @SerializedName("is_archived_to_sea") val isArchivedToSea: Boolean = false,
    @SerializedName("created_at") val createdAt: String,
    // 客户端增强展示字段（兼容离线/演示与全源场景回溯：伴聊 app / 手札 diary / 桌搭 desk_device）
    @SerializedName("source") val source: String? = null, // device | app | diary
    @SerializedName(value = "classic_note", alternate = ["culture_note", "classic_quote"]) val classicNote: String? = null,
    @SerializedName("env_snapshot") val envSnapshot: String? = null,
    @SerializedName(value = "heart_rate", alternate = ["heart_rate_bpm", "avg_heart_rate"]) val heartRate: Int? = null,
    @SerializedName(value = "capture_desc", alternate = ["vision_summary", "remedy_note"]) val captureDesc: String? = null,
    @SerializedName(value = "transcript", alternate = ["messages", "dialogue", "turns"]) val transcript: List<DialogueTurn>? = null,
    @SerializedName("reviews") val reviews: List<StarReviewDto>? = null,
    @SerializedName("media_items") val mediaItems: List<DiaryMediaItem>? = null,
    @SerializedName("is_demo") val isDemo: Boolean = false,
    // 跨端三源识别、真实抓拍/上传场景图列表与真实环境体征快照（无真实记录时为 null 绝不造假）
    @SerializedName(value = "source_channel", alternate = ["channel", "trigger_source", "entry_channel"])
    val sourceChannel: String? = null,
    @SerializedName(value = "scene_images", alternate = ["image_urls", "attachments", "images", "snapshot_urls"])
    val sceneImages: List<String>? = emptyList(),
    @SerializedName(value = "env_snapshot_text", alternate = ["environment_snapshot", "sensor_snapshot"])
    val envSnapshotText: String? = null,
    @SerializedName(value = "temperature", alternate = ["temperature_c", "temp_c"])
    val temperatureC: Float? = null,
    @SerializedName(value = "humidity", alternate = ["humidity_pct"])
    val humidityPct: Int? = null,
    @SerializedName("device_id") val deviceId: String? = null
)

data class DialogueTurn(
    @SerializedName("role") val role: String,
    @SerializedName(value = "text", alternate = ["content", "transcript_text"]) val text: String,
    @SerializedName(value = "time", alternate = ["created_at", "timestamp", "occurred_at"]) val time: String = "",
    @SerializedName(value = "image_uris", alternate = ["attachments", "image_urls", "images", "scene_images"])
    val imageUris: List<String>? = null
)

typealias StarTurnDto = DialogueTurn

data class StarPatchRequest(
    @SerializedName("title") val title: String? = null,
    @SerializedName("star_host") val starHost: String? = null,
    @SerializedName("color") val color: String? = null,
    @SerializedName("emotion_type") val emotionType: String? = null,
    @SerializedName("scene_tag") val sceneTag: String? = null,
    @SerializedName("tags") val tags: List<String>? = null,
    @SerializedName("is_favorite") val isFavorite: Boolean? = null,
    @SerializedName("is_archived_to_sea") val isArchivedToSea: Boolean? = null
)

data class StarReviewRequest(
    @SerializedName("new_color") val newColor: String? = null,
    @SerializedName("new_emotion_type") val newEmotionType: String? = null,
    @SerializedName("new_note") val newNote: String? = null
)

data class StarReviewDto(
    @SerializedName("id") val id: String,
    @SerializedName("star_id") val starId: String,
    @SerializedName("new_color") val newColor: String?,
    @SerializedName("new_emotion_type") val newEmotionType: String?,
    @SerializedName("new_note") val newNote: String?,
    @SerializedName("reviewed_at") val reviewedAt: String
)

data class StarReviewResultDto(
    @SerializedName("review") val review: StarReviewDto,
    @SerializedName("star") val star: StarDto
)

data class StarContinueRequest(
    @SerializedName("channel") val channel: String = "app",
    @SerializedName("force") val force: Boolean = false
)

data class StarContinueResultDto(
    @SerializedName("status") val status: String,
    @SerializedName("session") val session: SessionDto? = null,
    @SerializedName("existing_session_id") val existingSessionId: String? = null
)

// ==================== 长期记忆 ====================
data class MemoryDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("user_id") val userId: String = "demo",
    @SerializedName("type") val type: String = "explicit_preference",
    @SerializedName("content") val content: String = "",
    @SerializedName("importance") val importance: Float = 0.8f,
    @SerializedName("status") val status: String = "active",
    @SerializedName("created_at") val createdAt: String = "",
    @SerializedName("evidence") val evidence: Map<String, Any>? = null,
    @SerializedName("updated_at") val updatedAt: String? = null
)

data class MemoryTimelineDto(
    @SerializedName("timeline_id") val id: String,
    @SerializedName("node_count") val nodeCount: Int,
    @SerializedName("formatted_text") val formattedText: String,
    @SerializedName("nodes") val nodes: List<MemoryDto>
)

data class PhotoClaimDto(@SerializedName("label") val label: String)

data class PhotoFieldsDto(
    @SerializedName("scene") val scene: JsonElement?,
    @SerializedName("objects") val objects: List<PhotoClaimDto>?
)

data class PhotoAnalysisDto(
    @SerializedName("id") val id: String,
    @SerializedName("status") val status: String,
    @SerializedName("fields") val fields: PhotoFieldsDto
)

data class DiaryPhotoAnalysisDto(@SerializedName("photos") val photos: List<PhotoAnalysisDto>)

data class MemoryCreateRequest(
    @SerializedName("type") val type: String,
    @SerializedName("content") val content: String,
    @SerializedName("importance") val importance: Float = 0.8f,
    @SerializedName("evidence") val evidence: Map<String, Any>? = null
)

data class MemoryPatchRequest(
    @SerializedName("content") val content: String? = null,
    @SerializedName("status") val status: String? = null,
    @SerializedName("importance") val importance: Float? = null,
    @SerializedName("evidence") val evidence: Map<String, Any>? = null
)

// ==================== 6 字段中医动作卡 ====================
data class ActionCardDto(
    @SerializedName("id") val id: String,
    @SerializedName("code") val code: String,
    @SerializedName("state_label") val stateLabel: String?,
    @SerializedName("timing") val timing: String?,
    @SerializedName("duration") val duration: String?,
    @SerializedName("method") val method: String,
    @SerializedName("contraindication") val contraindication: String?,
    @SerializedName("source_ref") val sourceRef: String?,
    @SerializedName("category") val category: String?,
    @SerializedName("risk_level") val riskLevel: String = "light",
    @SerializedName(value = "title", alternate = ["name"]) val title: String = ""
)

data class ActionFeedbackRequest(
    @SerializedName("result") val result: String, // done | skipped | better
    @SerializedName("star_id") val starId: String? = null
)

// ==================== 用户个性化配置 & 隐私分项授权 ====================
data class UserConfigDto(
    @SerializedName("user_id") val userId: String = "demo",
    @SerializedName("personality_tone") val personalityTone: String = "gentle_healer",
    @SerializedName("empathy_ratio") val empathyRatio: Int = 75,
    @SerializedName("wake_word") val wakeWord: String = "白泽白泽",
    @SerializedName("ignore_foods") val ignoreFoods: List<String> = emptyList(),
    @SerializedName("sensitive_topics") val sensitiveTopics: List<String> = emptyList(),
    @SerializedName("dnd_start") val dndStart: String = "23:00",
    @SerializedName("dnd_end") val dndEnd: String = "08:00",
    @SerializedName("care_level") val careLevel: String = "moderate",
    @SerializedName("dark_avoid") val darkAvoid: Boolean = true,
    @SerializedName("vision_privacy") val visionPrivacy: Boolean = true,
    @SerializedName("skin_id") val skinId: String = "plush_sakura",
    @SerializedName("voice_id") val voiceId: String = "loli",
    @SerializedName("pending_star_id") val pendingStarId: String? = null,
    val solarTermAuto: Boolean = true,
    val chatBackgroundMode: String = "pure_white", // pure_white | subtle_watercolor
    val deviceVolume: Int = 65,
    val customVoiceSampleUri: String? = null,
    val voiceprintSampleUri: String? = null,
    val faceSampleUri: String? = null
)

data class UserConfigUpdateRequest(
    @SerializedName("personality_tone") val personalityTone: String? = null,
    @SerializedName("empathy_ratio") val empathyRatio: Int? = null,
    @SerializedName("wake_word") val wakeWord: String? = null,
    @SerializedName("ignore_foods") val ignoreFoods: List<String>? = null,
    @SerializedName("sensitive_topics") val sensitiveTopics: List<String>? = null,
    @SerializedName("dnd_start") val dndStart: String? = null,
    @SerializedName("dnd_end") val dndEnd: String? = null,
    @SerializedName("care_level") val careLevel: String? = null,
    @SerializedName("dark_avoid") val darkAvoid: Boolean? = null,
    @SerializedName("vision_privacy") val visionPrivacy: Boolean? = null,
    @SerializedName("skin_id") val skinId: String? = null,
    @SerializedName("voice_id") val voiceId: String? = null,
    @SerializedName("pending_star_id") val pendingStarId: String? = null
)

/**
 * 后端 UserConfigOut 可空安全接收模型（防止新注册用户数据库字段为 null 时被 Gson 反射注入非空属性引发 NPE）
 */
data class RemoteUserConfigDto(
    @SerializedName("user_id") val userId: String? = null,
    @SerializedName("personality_tone") val personalityTone: String? = null,
    @SerializedName("empathy_ratio") val empathyRatio: Int? = null,
    @SerializedName("wake_word") val wakeWord: String? = null,
    @SerializedName("ignore_foods") val ignoreFoods: List<String>? = null,
    @SerializedName("sensitive_topics") val sensitiveTopics: List<String>? = null,
    @SerializedName("dnd_start") val dndStart: String? = null,
    @SerializedName("dnd_end") val dndEnd: String? = null,
    @SerializedName("care_level") val careLevel: String? = null,
    @SerializedName("dark_avoid") val darkAvoid: Boolean? = null,
    @SerializedName("vision_privacy") val visionPrivacy: Boolean? = null,
    @SerializedName("skin_id") val skinId: String? = null,
    @SerializedName("voice_id") val voiceId: String? = null,
    @SerializedName("pending_star_id") val pendingStarId: String? = null
)

data class PrivacyConsentDto(
    val allowWearableSleep: Boolean = true,
    val allowWearableHeartStress: Boolean = true,
    val allowWearableStepsBody: Boolean = true,
    val allowDiaryMultimodalExtract: Boolean = true,
    val allowProactiveCare: Boolean = true,
    val coCareEnabled: Boolean = false,
    val coCareContactName: String = "",
    val coCareContactPhone: String = ""
)

// ==================== 结契设备、设备网关指令、五音遥控与提醒 ====================
data class DeviceDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("device_id") val deviceId: String = "",
    @SerializedName("name") val name: String? = null,
    @SerializedName("online_status") val onlineStatus: String = "offline",
    @SerializedName("default_user_id") val defaultUserId: String? = null,
    @SerializedName("firmware_version") val firmwareVersion: String? = null,
    // 桌搭实时环境与实景镜头扩展字段（兼容后端 devices 列表或详情返回）
    @SerializedName(value = "snapshot_url", alternate = ["last_snapshot_url", "camera_frame_url", "image_url"])
    val snapshotUrl: String? = null,
    @SerializedName(value = "stream_url", alternate = ["mjpeg_url", "video_stream_url"])
    val streamUrl: String? = null,
    @SerializedName(value = "snapshot_captured_at", alternate = ["last_seen_at", "updated_at"])
    val snapshotCapturedAt: String? = null,
    @SerializedName(value = "temperature", alternate = ["temperature_c", "temp_c"])
    val temperatureC: Float? = null,
    @SerializedName(value = "humidity", alternate = ["humidity_pct"])
    val humidityPct: Int? = null,
    @SerializedName(value = "battery", alternate = ["battery_pct", "battery_level"])
    val batteryPct: Int? = null,
    @SerializedName(value = "heart_rate", alternate = ["heart_rate_bpm"])
    val heartRateBpm: Int? = null,
    @SerializedName("created_at") val createdAt: String? = null
)

data class DeviceBoundUserDto(
    @SerializedName("user_id") val userId: String = "",
    @SerializedName("phone") val phone: String = "",
    @SerializedName("nickname") val nickname: String? = null,
    @SerializedName("bound_at") val boundAt: String? = null
)

data class DeviceDetailDto(
    @SerializedName("device") val device: DeviceDto,
    @SerializedName("online") val online: Boolean = false,
    @SerializedName("bound_users") val boundUsers: List<DeviceBoundUserDto> = emptyList(),
    @SerializedName("default_user_id") val defaultUserId: String? = null,
    @SerializedName("is_primary") val isPrimary: Boolean = false
) {
    val effectiveDefaultUserId: String?
        get() = defaultUserId ?: device.defaultUserId
}

data class DevicePrimaryUserUpdateRequest(
    @SerializedName("user_id") val userId: String
)

data class DeviceOnlineResultDto(
    @SerializedName("device_id") val deviceId: String = "",
    @SerializedName("online") val online: Boolean = false
)

data class DeviceCommandRequest(
    @SerializedName("type") val type: String, // command.display | command.voice | command.light
    @SerializedName("payload") val payload: Map<String, Any?> = emptyMap()
)

data class DeviceCommandResultDto(
    @SerializedName("sent") val sent: Boolean = false,
    @SerializedName("command_id") val commandId: String? = null
)

data class AudioTrackDto(
    @SerializedName("id") val id: String = "wu-gong",
    @SerializedName("name") val name: String = "",
    @SerializedName("element") val element: String = "宫",
    @SerializedName("description") val description: String = "",
    @SerializedName("duration_seconds") val durationSeconds: Int = 300,
    @SerializedName("audio_url") val audioUrl: String? = null
)

data class DeviceAudioRequest(
    @SerializedName("track_id") val trackId: String? = null,
    @SerializedName("action") val action: String, // play | stop
    @SerializedName("volume") val volume: Int? = null
)

data class DeviceAudioResultDto(
    @SerializedName("sent") val sent: Boolean = false,
    @SerializedName("command_id") val commandId: String? = null
)

data class DeviceSnapshotDto(
    @SerializedName(value = "snapshot_url", alternate = ["last_snapshot_url", "image_url", "camera_frame_url", "url"])
    val snapshotUrl: String? = null,
    @SerializedName(value = "frame_base64", alternate = ["image_base64", "snapshot_base64"])
    val frameBase64: String? = null,
    @SerializedName(value = "stream_url", alternate = ["mjpeg_url", "video_stream_url"])
    val streamUrl: String? = null,
    @SerializedName(value = "captured_at", alternate = ["snapshot_captured_at", "occurred_at", "updated_at"])
    val capturedAt: String? = null,
    @SerializedName("online_status") val onlineStatus: String? = null
)

data class DeviceBindRequest(
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("name") val name: String? = "书案白泽 · 守护礼盒",
    @SerializedName("pair_code") val pairCode: String? = null,
    @SerializedName("pairing_code") val pairingCode: String? = pairCode
)

data class DeviceBindResultDto(
    @SerializedName("device") val device: DeviceDto,
    @SerializedName("already_bound") val alreadyBound: Boolean = false,
    @SerializedName("device_key") val deviceKey: String? = null
)

data class ReminderDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("type") val type: String = "strong", // strong | surprise
    @SerializedName("trigger_time") val triggerTime: String = "",
    @SerializedName("text") val text: String = "",
    @SerializedName("status") val status: String = "pending",
    @SerializedName("device_id") val deviceId: String? = null,
    @SerializedName("user_id") val userId: String? = null,
    @SerializedName("related_session_id") val relatedSessionId: String? = null,
    @SerializedName("created_at") val createdAt: String? = null
)

data class ReminderCreateRequest(
    @SerializedName("type") val type: String = "strong",
    @SerializedName("trigger_time") val triggerTime: String,
    @SerializedName("text") val text: String,
    @SerializedName("device_id") val deviceId: String? = null,
    @SerializedName("related_session_id") val relatedSessionId: String? = null
)

data class ReminderUpdateRequest(
    @SerializedName("trigger_time") val triggerTime: String? = null,
    @SerializedName("text") val text: String? = null
)

data class ReminderStatusPatch(
    @SerializedName("status") val status: String
)

data class UploadResultDto(
    @SerializedName("kind") val kind: String = "image",
    @SerializedName("filename") val filename: String = "",
    @SerializedName("url") val url: String = "",
    @SerializedName("original_name") val originalName: String = "",
    @SerializedName("size") val size: Long = 0L
)

// ==================== 识人卷画像、九维心理线索观察、穿戴六维健康与灵签 ====================
data class NineTendencyScoresDto(
    @SerializedName("pinghe") val pinghe: Int = 70,     // 平和质
    @SerializedName("qixu") val qixu: Int = 62,         // 气虚质
    @SerializedName("yangxu") val yangxu: Int = 44,     // 阳虚质
    @SerializedName("yinxu") val yinxu: Int = 58,       // 阴虚质
    @SerializedName("tanshi") val tanshi: Int = 34,     // 痰湿质
    @SerializedName("shire") val shire: Int = 31,       // 湿热质
    @SerializedName("xueyu") val xueyu: Int = 39,       // 血瘀质
    @SerializedName("qiyu") val qiyu: Int = 68,         // 气郁质
    @SerializedName("tebing") val tebing: Int = 26      // 特禀质
) {
    fun asOrderedList(): List<Pair<String, Int>> = listOf(
        "平和" to pinghe,
        "气郁" to qiyu,
        "气虚" to qixu,
        "阴虚" to yinxu,
        "阳虚" to yangxu,
        "血瘀" to xueyu,
        "痰湿" to tanshi,
        "湿热" to shire,
        "特禀" to tebing
    )
}

/**
 * 对应《项目设计简介.docx》自研 Empathy 九维证据化心理线索观察结构（严守非医疗诊断边界）：
 * status 取值遵循文档：measured（有依据）/ no_evidence（无证据）/ insufficient（证据不足）/ llm_failed
 */
data class PsychDimensionClueDto(
    val key: String,
    val label: String,
    val score0To100: Int,          // 线索活跃度或平稳度（0~100）
    val baselineDeltaText: String, // 较个人历史基线变化（如 "较上周改善 14%" / "持平基线"）
    val status: String = "measured",
    val evidenceSource: String     // 证据来源说明（如 "手札记录 + 睡眠时长对比"）
)

/**
 * 对应智能穿戴六大健康维度（OPPO 健康互联架构预留 + 诚实数据来源标注）：
 * 睡眠 / 心率 / 压力 / 身体(体重体脂BMI) / 运动(步数活动时长) / 每日心情
 */
data class WearableHealthSnapshotDto(
    @SerializedName("rmssd") val rmssd: Float? = null,
    @SerializedName("spo2") val spo2: Float? = null,
    @SerializedName("sleep_hours") val sleepHours: Float? = null,
    @SerializedName("deep_sleep_hours") val deepSleepHours: Float? = null,
    @SerializedName("light_sleep_hours") val lightSleepHours: Float? = null,
    @SerializedName("awake_count") val awakeCount: Int? = null,
    @SerializedName("sleep_quality_score") val sleepQualityScore: Int? = null,
    @SerializedName("resting_hr") val restingHr: Int? = null,
    @SerializedName("current_hr") val currentHr: Int? = null,
    @SerializedName("stress_index") val stressIndex: Int? = null, // 0~100
    @SerializedName("stress_trend") val stressTrend: String = "",
    @SerializedName("weight_kg") val weightKg: Float? = null,
    @SerializedName("body_fat_pct") val bodyFatPct: Float? = null,
    @SerializedName("muscle_pct") val musclePct: Float? = null,
    @SerializedName("bmi") val bmi: Float? = null,
    @SerializedName("steps") val steps: Int? = null,
    @SerializedName("active_minutes") val activeMinutes: Int? = null,
    @SerializedName("daily_mood") val dailyMood: String = "",
    @SerializedName("desk_camera_frame_url") val deskCameraFrameUrl: String? = null,
    @SerializedName("data_source") val dataSource: String = "", // oppo_health | desk_sensor | body_scale | sandbox_demo
    @SerializedName("updated_at") val updatedAt: String = "",
    @SerializedName("is_demo") val isDemo: Boolean = false,
    @SerializedName("measured_at") val measuredAt: String? = null,
    @SerializedName("quality_by_metric") val qualityByMetric: Map<String, Float> = emptyMap(),
    @SerializedName("activity_state") val activityState: String = "unknown"
)

data class HealthFactDto(
    val id: String, val metric: String, val value: Double, val unit: String, val origin: String,
    @SerializedName("source_event_id") val sourceEventId: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("measured_at") val measuredAt: String
)

data class HealthResponseDto(
    @SerializedName("schema_version") val schemaVersion: Int,
    val target: String, val facts: List<HealthFactDto>, val assessment: Map<String, Any>?,
    @SerializedName("safety_action") val safetyAction: Map<String, String>?,
    @SerializedName("degradation_level") val degradationLevel: Int,
    @SerializedName("confidence_pct") val confidencePct: Double?,
    @SerializedName("confidence_interval_pct") val confidenceIntervalPct: List<Double>?,
    @SerializedName("coverage_pct") val coveragePct: Double?,
    @SerializedName("delta_task") val deltaTask: Double?,
    @SerializedName("calibration_id") val calibrationId: String?,
    @SerializedName("descriptive_summary") val descriptiveSummary: Map<String, Any>?,
    @SerializedName("confidence_status") val confidenceStatus: String,
    @SerializedName("quality_flags") val qualityFlags: List<Map<String, String?>>,
    @SerializedName("imputed_flags") val imputedFlags: List<Map<String, String?>>,
    @SerializedName("missing_reasons") val missingReasons: Map<String, String>,
    @SerializedName("conflict_status") val conflictStatus: String,
    @SerializedName("reason_codes") val reasonCodes: List<String>,
    @SerializedName("evidence_ids") val evidenceIds: List<String>,
    @SerializedName("measured_at") val measuredAt: String?,
    @SerializedName("received_at") val receivedAt: String, @SerializedName("as_of") val asOf: String,
    @SerializedName("valid_until") val validUntil: String?, @SerializedName("policy_version") val policyVersion: String,
    @SerializedName("is_demo") val isDemo: Boolean
)

object DemoSnapshotFactory {
    fun createSandboxDemo() = WearableHealthSnapshotDto(
        sleepHours = 6.9f,
        deepSleepHours = 1.8f,
        lightSleepHours = 4.2f,
        awakeCount = 1,
        sleepQualityScore = 82,
        restingHr = 66,
        currentHr = 74,
        stressIndex = 46,
        stressTrend = "较个人基线回落 8%",
        weightKg = 56.5f,
        bodyFatPct = 19.4f,
        musclePct = 38.6f,
        bmi = 20.0f,
        steps = 6840,
        activeMinutes = 42,
        dailyMood = "平和",
        dataSource = "sandbox_demo",
        updatedAt = "今日 08:30",
        isDemo = true
    )
}

data class BreathingRecordDto(
    val id: String,
    val dateLabel: String,
    val preHr: Int,
    val postHr: Int,
    val durationSec: Int,
    val measurementSource: String? = null
) {
    val hasMeasuredHeartRate: Boolean get() = !measurementSource.isNullOrBlank() && preHr > 0 && postHr > 0
}

data class DailyLotDto(
    @SerializedName("date") val date: String = "",
    @SerializedName(value = "title", alternate = ["sign_title"]) val title: String = "",
    @SerializedName(value = "poem", alternate = ["sign_poem"]) val poem: String = "",
    @SerializedName(value = "yi_short", alternate = ["yi"]) val yiShort: String = "顺时安居、专注一事",
    @SerializedName(value = "ji_short", alternate = ["ji"]) val jiShort: String = "熬夜久思、急躁争执",
    @SerializedName(value = "whisper", alternate = ["detail"]) val whisper: String = "",
    @SerializedName("sign_no") val signNo: String = "01",
    @SerializedName("fortune_rank") val fortuneRank: String = "大吉", // 大吉 | 中吉 | 小吉 | 平签
    @SerializedName("source") val source: String = "fallback"
)

data class RemoteProfileDto(
    @SerializedName("portrait") val portrait: Wf3PortraitDto? = null,
    @SerializedName("config_suggestions") val configSuggestions: List<Wf3ConfigSuggestionDto>? = null,
    @SerializedName("evidence") val evidence: List<Wf3EvidenceDto>? = null,
    @SerializedName("updated_at") val updatedAt: String? = null
) {
    val hasPortrait: Boolean
        get() = portrait != null

    val nineTendencies: NineTendencyScoresDto?
        get() = portrait?.constitution?.scores?.let { scores ->
            val ordered = listOf("pinghe", "qixu", "yangxu", "yinxu", "tanshi", "shire", "xueyu", "qiyu", "tebing")
                .map { scores[it]?.takeIf { score -> score in 0..100 } ?: return null }
            NineTendencyScoresDto(ordered[0], ordered[1], ordered[2], ordered[3], ordered[4], ordered[5], ordered[6], ordered[7], ordered[8])
        }

    val constitutionSummary: String?
        get() = portrait?.constitution?.summaryText?.trim()?.takeIf { it.isNotEmpty() }

    val emotionWeather: String?
        get() = portrait?.emotionWeather?.trim()?.takeIf { it.isNotEmpty() }

    val rhythmScore: Int?
        get() = portrait?.rhythm?.score?.takeIf { it in 0..100 }

    val rhythmComment: String?
        get() = portrait?.rhythm?.comment?.trim()?.takeIf { it.isNotEmpty() }

    val breathingEffectNote: String?
        get() = portrait?.rhythm?.breathingEffectNote?.trim()?.takeIf { it.isNotEmpty() }

    val stressWords: List<Wf3StressWordDto>
        get() = portrait?.stressWordcloud.orEmpty()
            .filter { it.word.isNotBlank() }
            .sortedByDescending { it.weight }

    val careNotes: Wf3CareNotesDto?
        get() = portrait?.careNotes

    val disclaimer: String?
        get() = portrait?.disclaimer?.trim()?.takeIf { it.isNotEmpty() }

    val pendingFoodTaboos: List<String>
        get() = configSuggestions.orEmpty()
            .filter { it.field == "ignore_foods" && (it.action == null || it.action == "append") }
            .flatMap { suggestion ->
                val value = suggestion.value
                val terms = if (value?.isJsonArray == true) value.asJsonArray.toList() else listOfNotNull(value)
                terms.mapNotNull { it.takeIf { item -> item.isJsonPrimitive && item.asJsonPrimitive.isString }?.asString?.trim() }
                    .filter { it.isNotEmpty() }
            }.distinct()
}

data class Wf3PortraitDto(
    @SerializedName("constitution") val constitution: Wf3ConstitutionDto? = null,
    @SerializedName("emotion_weather") val emotionWeather: String? = null,
    @SerializedName("stress_wordcloud") val stressWordcloud: List<Wf3StressWordDto>? = null,
    @SerializedName("rhythm") val rhythm: Wf3RhythmDto? = null,
    @SerializedName("care_notes") val careNotes: Wf3CareNotesDto? = null,
    @SerializedName("disclaimer") val disclaimer: String? = null
)

data class Wf3ConstitutionDto(
    @SerializedName("scores") val scores: Map<String, Int?>? = null,
    @SerializedName("primary_tendency") val primaryTendency: String? = null,
    @SerializedName("secondary_tendencies") val secondaryTendencies: List<String>? = null,
    @SerializedName("summary_text") val summaryText: String? = null
)

data class Wf3StressWordDto(
    @SerializedName("word") val word: String = "",
    @SerializedName("weight") val weight: Int = 50,
    @SerializedName("four_symbol") val fourSymbol: String? = null
)

data class Wf3RhythmDto(
    @SerializedName("score") val score: Int? = null,
    @SerializedName("comment") val comment: String? = null,
    @SerializedName("breathing_effect_note") val breathingEffectNote: String? = null
)

data class Wf3CareNotesDto(
    @SerializedName("tea") val tea: String? = null,
    @SerializedName("diet") val diet: String? = null,
    @SerializedName("acupoint") val acupoint: String? = null,
    @SerializedName("routine") val routine: String? = null
)

data class Wf3ConfigSuggestionDto(
    @SerializedName("field") val field: String? = null,
    @SerializedName("action") val action: String? = null,
    @SerializedName("value") val value: com.google.gson.JsonElement? = null,
    @SerializedName("reason") val reason: String? = null,
    @SerializedName("requires_confirm") val requiresConfirm: Boolean? = true
)

data class Wf3EvidenceDto(
    @SerializedName("source") val source: String = "",
    @SerializedName("ref") val ref: String = ""
)

data class Wf2ProfileCluesRequest(
    @SerializedName("stress_keywords") val stressKeywords: List<String> = emptyList(),
    @SerializedName("suggested_ignore_foods") val suggestedIgnoreFoods: List<String> = emptyList(),
    @SerializedName("habit_clues") val habitClues: List<String> = emptyList()
)

data class RhythmStatsInputDto(
    @SerializedName("late_night_sessions_7d") val lateNightSessions7d: Int = 0,
    @SerializedName("avg_heart_rate_bpm") val avgHeartRateBpm: Float? = null,
    @SerializedName("avg_hr_drop_after_breathing") val avgHrDropAfterBreathing: Float? = null,
    @SerializedName("env_abnormal_notes") val envAbnormalNotes: List<String> = emptyList()
)

data class ProfileTriggerRequest(
    @SerializedName("trigger") val trigger: String = "manual", // onboarding_quiz | star_archived | biometric_sync | manual
    @SerializedName("quiz") val quiz: Map<String, Any>? = null,
    @SerializedName("star_id") val starId: String? = null,
    @SerializedName("new_clues") val newClues: Wf2ProfileCluesRequest? = null,
    @SerializedName("rhythm_stats") val rhythmStats: RhythmStatsInputDto? = null
)

data class ProfileTriggerResponseDto(
    @SerializedName("status") val status: String = "ok",
    @SerializedName("error_code") val errorCode: String? = null,
    @SerializedName("portrait") val portrait: Wf3PortraitDto? = null,
    @SerializedName("config_suggestions") val configSuggestions: List<Wf3ConfigSuggestionDto>? = null,
    @SerializedName("memories") val memories: List<MemoryDto>? = null,
    @SerializedName("evidence") val evidence: List<Wf3EvidenceDto>? = null,
    @SerializedName("updated_at") val updatedAt: String? = null,
    @SerializedName("preserved_previous") val preservedPrevious: Boolean = false
) {
    fun toRemoteProfileDto(): RemoteProfileDto = RemoteProfileDto(
        portrait = portrait,
        configSuggestions = configSuggestions,
        evidence = evidence,
        updatedAt = updatedAt
    )
}

// ==================== WF6 双风格报告接口模型（对齐 POST/GET /api/v1/reports） ====================
data class ReportCreateRequestDto(
    @SerializedName("style") val style: String = "medical_reference", // medical_reference | guofeng_scroll
    @SerializedName("period_start") val periodStart: String,
    @SerializedName("period_end") val periodEnd: String
)

data class ReportListItemDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("report_id") val reportId: String? = null,
    @SerializedName("style") val style: String = "medical_reference",
    @SerializedName("period_start") val periodStart: String = "",
    @SerializedName("period_end") val periodEnd: String = "",
    @SerializedName("status") val status: String = "ok",
    @SerializedName("error_code") val errorCode: String? = null,
    @SerializedName("generated_at") val generatedAt: String? = null,
    @SerializedName("created_at") val createdAt: String? = null
)

data class ReportOutDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("report_id") val reportId: String? = null,
    @SerializedName("user_id") val userId: String? = null,
    @SerializedName("style") val style: String = "medical_reference",
    @SerializedName("period_start") val periodStart: String = "",
    @SerializedName("period_end") val periodEnd: String = "",
    @SerializedName("status") val status: String = "ok",
    @SerializedName("markdown_report") val markdownReport: String = "",
    @SerializedName("medical_data") val medicalData: Map<String, Any>? = null,
    @SerializedName("guofeng_data") val guofengData: Map<String, Any>? = null,
    @SerializedName("validation") val validation: Map<String, Any>? = null,
    @SerializedName("error_code") val errorCode: String? = null,
    @SerializedName("generated_at") val generatedAt: String? = null,
    @SerializedName("created_at") val createdAt: String? = null
)

/** 后端声纹核验结果（嵌入 /api/v1/asr/transcribe 与 /api/v1/voiceprint/verify） */
data class SpeakerMatchDto(
    @SerializedName("role") val role: String = "unenrolled", // owner | uncertain | guest | unenrolled | disabled | too_short | unavailable
    @SerializedName("verified_owner") val verifiedOwner: Boolean = false,
    @SerializedName("is_guest") val isGuest: Boolean = false,
    @SerializedName("confidence") val confidence: Float? = null,
    @SerializedName("owner_name") val ownerName: String? = null,
    @SerializedName("voiced_ms") val voicedMs: Int = 0,
    @SerializedName("reason") val reason: String = ""
)

/** 发消息透传给 WF1 的说话人身份上下文（对齐 backend WF1Input.speaker_context） */
data class SpeakerContextDto(
    @SerializedName("role") val role: String = "unknown", // owner | uncertain | guest | unknown
    @SerializedName("display_name") val displayName: String? = null,
    @SerializedName("confidence") val confidence: Float? = null,
    @SerializedName("verified_owner") val verifiedOwner: Boolean = false,
    @SerializedName("reason") val reason: String? = null
)

/** 主人声纹档案状态（GET /api/v1/voiceprint/status） */
data class VoiceprintStatusDto(
    @SerializedName("enrolled") val enrolled: Boolean = false,
    @SerializedName("enabled") val enabled: Boolean = true,
    @SerializedName("sample_count") val sampleCount: Int = 0,
    @SerializedName("recommended_samples") val recommendedSamples: Int = 3,
    @SerializedName("display_name") val displayName: String? = null,
    @SerializedName("sensitivity") val sensitivity: String = "balanced", // relaxed | balanced | strict
    @SerializedName("owner_threshold") val ownerThreshold: Float = 0.60f,
    @SerializedName("guest_threshold") val guestThreshold: Float = 0.42f,
    @SerializedName("engine_ready") val engineReady: Boolean = false,
    @SerializedName("model_present") val modelPresent: Boolean = false,
    @SerializedName("model_name") val modelName: String = "3dspeaker_campplus_zh_16k",
    @SerializedName("updated_at") val updatedAt: String? = null
)

/** 声纹单句录入结果（POST /api/v1/voiceprint/enroll） */
data class VoiceprintEnrollResultDto(
    @SerializedName("enrolled") val enrolled: Boolean = true,
    @SerializedName("sample_count") val sampleCount: Int = 0,
    @SerializedName("recommended_samples") val recommendedSamples: Int = 3,
    @SerializedName("completed") val completed: Boolean = false,
    @SerializedName("voiced_ms") val voicedMs: Int = 0,
    @SerializedName("display_name") val displayName: String? = null,
    @SerializedName("message") val message: String = ""
)

/** 声纹开关与灵敏度设置请求（PATCH /api/v1/voiceprint/settings） */
data class VoiceprintSettingsRequest(
    @SerializedName("enabled") val enabled: Boolean? = null,
    @SerializedName("display_name") val displayName: String? = null,
    @SerializedName("sensitivity") val sensitivity: String? = null
)

/** 后端中文语音转文字 + 声纹核验响应（POST /api/v1/asr/transcribe） */
data class AsrTranscribeResultDto(
    @SerializedName("text") val text: String = "",
    @SerializedName("emotion") val emotion: String? = null,
    @SerializedName("duration_ms") val durationMs: Int = 0,
    @SerializedName("engine") val engine: String = "sherpa-sense-voice",
    @SerializedName("speaker") val speaker: SpeakerMatchDto? = null
)
