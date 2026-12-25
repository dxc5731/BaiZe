"""A <-> B 工作流契约模型 v1（WF1 / WF2 / WF3）。

设计原则：
1. 字段只增不改：所有模型统一配置 ``extra="ignore"``，未知新增字段不会触发校验报错；
2. 100% 无状态：B 侧只消费纯 Pydantic 对象并产出结构化事件 / 结果，绝不接触数据库 Session 或写 SQL；
3. 对齐 ``a-side-contract-ready``（A 侧已落地表结构与 SSE 契约）：
   - ``WF1Event.to_sse_item()`` 返回 ``{"event": str, "data": dict}``；
   - ``WF1ResponseMetaEvent.side_effects`` 为 ``list[WF1SideEffect]``（默认 ``[]``）；
   - ``WF1`` 流中 ``response_meta`` 与 ``error`` 互斥，不同时出现；
   - ``WF2StarPayload.classic_note`` / ``care_note`` 均为 ``str | None``（直接落 ``stars`` 表 Text 列）；
   - ``WF2Result.memories`` 为 ``list[MemoryItem]``（兼容别名 ``memory_updates``）；
   - ``WF3Input`` 支持 ``{trigger, quiz?}`` 透传；
   - ``WF3ProfileResult.config_suggestions`` 为 ``list[WF3ConfigSuggestion]``（对齐 ``user_profiles`` 表）。
"""

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

CONTRACT_VERSION = "1.0.0"

# 推荐超时阈值（秒）：B 内部先做超时与兜底，A 外层可略大于此值做最后保险
WF1_FIRST_TOKEN_TIMEOUT_SECONDS = 10
WF1_TOTAL_TIMEOUT_SECONDS = 30
WF2_TIMEOUT_SECONDS = 25
WF3_TIMEOUT_SECONDS = 30

# ============================================================================
# 基础类型与冻结枚举
# ============================================================================

ChannelType = Literal["app", "device"]
TriggerSource = Literal["chat", "voice_companion", "home_voice", "silent_comfort", "reminder_reply", "hd_capture_followup"]

FourSymbol = Literal["qinglong", "zhuque", "baihu", "xuanwu"]
StarHost = Literal[
    # 东方苍龙
    "角", "亢", "氐", "房", "心", "尾", "箕",
    # 南方朱雀
    "井", "鬼", "柳", "星", "张", "翼", "轸",
    # 西方白虎
    "奎", "娄", "胃", "昴", "毕", "觜", "参",
    # 北方玄武
    "斗", "牛", "女", "虚", "危", "室", "壁",
]
StarColor = Literal["danzhu", "hupo", "shuangyue", "cangdai", "xuanming", "wenyu"]
EmotionType = Literal["xi", "si", "you", "nu", "kong", "he"]
ExpressionType = Literal["happy", "proud", "empathetic", "sad", "encourage", "surprised", "calm", "thinking", "sleepy"]
RiskLevel = Literal["low", "medium", "high"]

MemoryType = Literal["repeated_event", "ongoing_stress", "explicit_preference", "ongoing_goal"]
MemoryStatus = Literal["active", "archived"]
MemoryRelationType = Literal["Cause", "React", "Changed", "HinderedBy", "Want", "Reason", "SameTopic"]

ControlCommandType = Literal["command.display", "command.voice", "command.light"]
ControlCommandPriority = Literal["low", "normal", "high"]
VisionPrivacyAction = Literal["close", "open"]
AudioTrackCode = Literal["gong", "shang", "jue", "zhi", "yu", "stop"]

WorkflowStatus = Literal["ok", "degraded", "failed"]
WorkflowErrorCode = Literal["wf_timeout", "llm_failed", "invalid_output"]
WF3Trigger = Literal["onboarding_quiz", "star_archived", "biometric_sync", "manual"]

ConstitutionKey = Literal[
    "pinghe",  # 平和倾向
    "qixu",    # 气虚倾向
    "yangxu",  # 阳虚倾向
    "yinxu",   # 阴虚倾向
    "tanshi",  # 痰湿倾向
    "shire",   # 湿热倾向
    "xueyu",   # 血瘀倾向
    "qiyu",    # 气郁倾向
    "tebing",  # 特禀倾向
]

FOUR_SYMBOL_HOSTS: dict[FourSymbol, tuple[StarHost, ...]] = {
    "qinglong": ("角", "亢", "氐", "房", "心", "尾", "箕"),
    "zhuque": ("井", "鬼", "柳", "星", "张", "翼", "轸"),
    "baihu": ("奎", "娄", "胃", "昴", "毕", "觜", "参"),
    "xuanwu": ("斗", "牛", "女", "虚", "危", "室", "壁"),
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ContractBase(BaseModel):
    """契约公共基类：忽略未知字段，保证字段只增不改向后兼容。"""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


# ============================================================================
# 公共嵌套对象
# ============================================================================


class HistoryMessage(ContractBase):
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime | None = None
    emotion_tag: str | None = None
    attachments: list[dict[str, Any]] | None = None


class MemoryItem(ContractBase):
    id: str | None = None
    type: MemoryType
    content: str = Field(min_length=1)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    status: MemoryStatus = "active"
    evidence: dict[str, Any] | None = None
    embedding: list[float] | None = None
    created_at: datetime | None = None

    @field_validator("type", mode="before")
    @classmethod
    def _normalize_memory_type(cls, value: Any) -> Any:
        # 兼容历史写法 "preference"，统一归一为冻结枚举 "explicit_preference"
        if value == "preference":
            return "explicit_preference"
        return value


class MemoryEdgeItem(ContractBase):
    """THEANINE 关系感知记忆图有向边（固定由较早节点指向较晚节点）。"""

    id: str | None = None
    src_memory_id: str
    dst_memory_id: str
    relation_type: MemoryRelationType
    evidence_quote: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class MemoryTimelineItem(ContractBase):
    """THEANINE Phase II 展开并剪枝后的单条记忆演变时间线。"""

    timeline_id: str
    nodes: list[MemoryItem] = Field(default_factory=list)
    edges: list[MemoryEdgeItem] = Field(default_factory=list)
    seed_score: float = 0.0
    formatted_text: str = ""


class UserConfigSnapshot(ContractBase):
    personality_tone: str | None = None
    empathy_ratio: int | None = Field(default=None, ge=0, le=100)
    wake_word: str | None = None
    ignore_foods: list[str] = Field(default_factory=list)
    sensitive_topics: list[str] = Field(default_factory=list)
    care_level: str | None = None
    dnd_start: str | None = None
    dnd_end: str | None = None
    dark_avoid: bool | None = None
    vision_privacy: bool | None = None
    skin_id: str | None = None
    voice_id: str | None = None


class DeviceContext(ContractBase):
    device_id: str
    online: bool = False
    firmware_version: str | None = None
    temperature_c: float | None = None
    humidity_pct: float | None = None
    heart_rate_bpm: int | None = None
    spo2_pct: int | None = None


class StarContext(ContractBase):
    star_id: str
    title: str
    summary: str
    four_symbol: str | None = None
    star_host: str | None = None
    color: str | None = None
    emotion_type: str | None = None
    star_time: datetime | None = None
    original_excerpt: str | None = None


class MultimodalInput(ContractBase):
    paralinguistic_tag: str | None = None
    speech_pace: str | None = None
    image_urls: list[str] = Field(default_factory=list)
    is_hd_capture: bool = False


class SpeakerContext(ContractBase):
    """声纹核验说话人上下文（主人 / 灰区待确认 / 陌生访客）。"""

    role: Literal["owner", "uncertain", "guest", "unknown"] = "unknown"
    display_name: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    verified_owner: bool = False
    reason: str | None = None


# ============================================================================
# WF1：实时多模态陪伴与调理对话（流式 AsyncIterator[WF1Event]）
# ============================================================================


class EventSceneContext(ContractBase):
    scene: Literal["high_sugar_diet", "late_night_gaming", "academic_checkin", "exercise_checkin", "general_chat"]
    visual_fact: str = Field(default="", max_length=160)
    source: Literal["vision", "sample", "metadata", "text", "time"] = "text"


class WF1Input(ContractBase):
    """WF1 入参。

    必填字段（仅 3 个）：``request_id``、``user_id``、``session_id``；
    ``message`` 在 ``trigger_source="silent_comfort"`` 场景允许为空字符串，常规对话建议必传；
    其余上下文均为可选，缺省时按默认值安全降级。
    """

    # 必填
    request_id: str
    user_id: str
    session_id: str

    # 条件必填（常规发言传入文本；无声求安慰允许空字符串）
    message: str = ""

    # 可选上下文
    channel: ChannelType = "app"
    is_guest: bool = False
    trigger_source: TriggerSource = "chat"
    history: list[HistoryMessage] = Field(default_factory=list)
    memories: list[MemoryItem] = Field(default_factory=list)
    memory_edges: list[MemoryEdgeItem] = Field(default_factory=list)
    config: UserConfigSnapshot | None = None
    device_context: DeviceContext | None = None
    star_context: StarContext | None = None
    portrait_summary: dict[str, Any] | None = None
    health_context: dict[str, Any] = Field(default_factory=dict)
    event_scene: EventSceneContext | None = None
    feedback_history: list[dict[str, Any]] = Field(default_factory=list)
    multimodal: MultimodalInput | None = None
    speaker_context: SpeakerContext | None = None
    client_time: datetime | None = None


class WF1EventBase(ContractBase):
    """WF1 流式事件公共方法。"""

    event: str

    def to_sse_item(self) -> dict[str, Any]:
        """返回 ``{"event": <事件名>, "data": <不含 event 的 JSON dict>}``。"""
        return {
            "event": self.event,
            "data": self.model_dump(mode="json", exclude={"event"}),
        }


class WF1MetaEvent(WF1EventBase):
    """A 侧内部消费用于链路追踪，不下发给客户端 SSE。"""

    event: Literal["meta"] = "meta"
    request_id: str
    session_id: str
    model: str = "baize-wf1"
    started_at: datetime = Field(default_factory=utcnow)


class WF1ExpressionHintEvent(WF1EventBase):
    """首行 [META] 解析完成后即刻下发的早期表情/情绪提示事件，让前端在正文流式输出前就同步切换白泽动作。"""

    event: Literal["expression_hint"] = "expression_hint"
    request_id: str
    expression: ExpressionType = "calm"
    emotion_tag: str = "calm"


class WF1TextDeltaEvent(WF1EventBase):
    event: Literal["text_delta"] = "text_delta"
    request_id: str
    # 对齐现网 messages.py 与 sse-events.md 的字段名 `text`
    text: str


class WF1ControlCmdEvent(WF1EventBase):
    """A 侧服务端执行并转发给桌搭设备，不下发给 App SSE。"""

    event: Literal["control_cmd"] = "control_cmd"
    request_id: str
    command_type: ControlCommandType
    payload: dict[str, Any] = Field(default_factory=dict)
    ttl_seconds: int = Field(default=30, ge=1, le=300)
    priority: ControlCommandPriority = "normal"


class RenameWakeWordEffect(ContractBase):
    type: Literal["rename_wake_word"] = "rename_wake_word"
    wake_word: str = Field(min_length=1, max_length=64)


class CreateReminderEffect(ContractBase):
    type: Literal["create_reminder"] = "create_reminder"
    trigger_time: datetime
    text: str = Field(min_length=1)
    reminder_type: Literal["strong", "surprise"] = "strong"


class SetVisionPrivacyEffect(ContractBase):
    type: Literal["set_vision_privacy"] = "set_vision_privacy"
    action: VisionPrivacyAction


class PlayAudioEffect(ContractBase):
    type: Literal["play_audio"] = "play_audio"
    track_code: AudioTrackCode
    action: Literal["play", "stop"] = "play"


class RequestHdCaptureEffect(ContractBase):
    type: Literal["request_hd_capture"] = "request_hd_capture"
    reason: str = Field(min_length=1)


WF1SideEffect = Annotated[
    RenameWakeWordEffect
    | CreateReminderEffect
    | SetVisionPrivacyEffect
    | PlayAudioEffect
    | RequestHdCaptureEffect,
    Field(discriminator="type"),
]


class WF1ResponseMetaEvent(WF1EventBase):
    """正常或首字前降级兜底时的收尾元信息（与 WF1ErrorEvent 互斥，不同时出现）。"""

    event: Literal["response_meta"] = "response_meta"
    request_id: str
    session_id: str
    expression: ExpressionType = "calm"
    action_card_id: str | None = None
    action_card_code: str | None = None
    emotion_tag: str = "calm"
    risk_level: RiskLevel = "low"
    safety_intercepted: bool = False
    degraded: bool = False
    error_code: WorkflowErrorCode | None = None
    memory_updates: list[MemoryItem] = Field(default_factory=list)
    side_effects: list[WF1SideEffect] = Field(default_factory=list)
    state_snapshot: dict[str, Any] | None = None
    conflict_policy: str | None = None
    finished_at: datetime = Field(default_factory=utcnow)


class WF1ErrorEvent(WF1EventBase):
    """不可恢复中断事件（与 WF1ResponseMetaEvent 互斥，出现时 A 侧不落库半截助手消息）。"""

    event: Literal["error"] = "error"
    request_id: str
    code: WorkflowErrorCode
    message: str
    retryable: bool = True
    partial: bool = False


WF1Event = Annotated[
    WF1MetaEvent
    | WF1ExpressionHintEvent
    | WF1TextDeltaEvent
    | WF1ControlCmdEvent
    | WF1ResponseMetaEvent
    | WF1ErrorEvent,
    Field(discriminator="event"),
]


# ============================================================================
# WF2：会话关闭凝星归档（异步 JSON，B 返回 payload，A 负责写库）
# ============================================================================


class RecentStarSummary(ContractBase):
    star_id: str
    title: str
    four_symbol: str | None = None
    star_host: str | None = None
    color: str | None = None
    emotion_type: str | None = None
    star_time: datetime | None = None


class WF2Input(ContractBase):
    request_id: str
    user_id: str
    session_id: str
    source: ChannelType = "app"
    is_guest: bool = False
    messages: list[HistoryMessage] = Field(default_factory=list)
    recent_stars: list[RecentStarSummary] = Field(default_factory=list)
    device_context: DeviceContext | None = None
    client_time: datetime | None = None


class WF2CareDetail(ContractBase):
    """可选结构化调理附加信息（不直接写入 stars.care_note 文本列）。"""

    tea_suggestion: str | None = None
    acupoint_code: str | None = None
    avg_heart_rate_bpm: int | None = None
    late_night_flag: bool = False


class WF2ProfileClues(ContractBase):
    stress_keywords: list[str] = Field(default_factory=list)
    suggested_ignore_foods: list[str] = Field(default_factory=list)
    habit_clues: list[str] = Field(default_factory=list)


class WF2StarPayload(ContractBase):
    """凝星结果主体（直接映射 A 侧 ``stars`` 表）。

    说明：
    - ``id`` 由 A 侧落库生成；
    - ``original_locked`` 由 A 侧直接从 ``messages`` 表拼接锁死，不依赖大模型复述原文；
    - ``star_host`` 统一为 28 星宿单字标准名（如 ``"虚"``、``"角"``）；
    - ``classic_note`` 与 ``care_note`` 均为可空纯文本，直接写入 ``stars.classic_note / care_note``。
    """

    title: str = Field(min_length=1, max_length=64)
    summary: str = Field(min_length=1)
    four_symbol: FourSymbol
    star_host: StarHost
    color: StarColor
    emotion_type: EmotionType
    scene_tag: str | None = None
    tags: list[str] = Field(default_factory=list)
    source: Literal["app", "device", "workflow"] = "app"
    star_time: datetime
    classic_note: str | None = None
    care_note: str | None = None
    care_detail: WF2CareDetail | None = None

    @model_validator(mode="after")
    def _validate_host_belongs_to_symbol(self) -> "WF2StarPayload":
        valid_hosts = FOUR_SYMBOL_HOSTS[self.four_symbol]
        if self.star_host not in valid_hosts:
            raise ValueError(
                f"star_host={self.star_host!r} 不属于 four_symbol={self.four_symbol!r}，"
                f"合法星宿为 {valid_hosts}"
            )
        return self


class WF2Result(ContractBase):
    status: WorkflowStatus = "ok"
    archived: bool
    reason: str | None = None
    error_code: WorkflowErrorCode | None = None
    star: WF2StarPayload | None = None
    memories: list[MemoryItem] = Field(
        default_factory=list,
        validation_alias=AliasChoices("memories", "memory_updates"),
    )
    profile_clues: WF2ProfileClues | None = None

    @model_validator(mode="after")
    def _validate_archive_consistency(self) -> "WF2Result":
        if self.archived and self.star is None:
            raise ValueError("archived=True 时必须提供 star")
        if not self.archived and self.star is not None:
            raise ValueError("archived=False 时 star 必须为 None")
        return self


# ============================================================================
# WF3：“白泽识人卷”动态身心画像迭代（异步 JSON，失败不影响凝星）
# ============================================================================


class RhythmStatsInput(ContractBase):
    late_night_sessions_7d: int = Field(default=0, ge=0)
    avg_heart_rate_bpm: float | None = None
    avg_hr_drop_after_breathing: float | None = None
    env_abnormal_notes: list[str] = Field(default_factory=list)


class ConstitutionPortrait(ContractBase):
    scores: dict[ConstitutionKey, int]
    primary_tendency: ConstitutionKey
    secondary_tendencies: list[ConstitutionKey] = Field(default_factory=list)
    summary_text: str

    @model_validator(mode="after")
    def _validate_scores(self) -> "ConstitutionPortrait":
        for key, value in self.scores.items():
            if not (0 <= value <= 100):
                raise ValueError(f"constitution score {key}={value} 超出 0~100 范围")
        return self


class StressWordItem(ContractBase):
    word: str = Field(min_length=1)
    weight: int = Field(ge=1, le=100)
    four_symbol: FourSymbol | None = None


class RhythmSummary(ContractBase):
    score: int = Field(ge=0, le=100)
    comment: str
    breathing_effect_note: str | None = None


class CareNotesFourColumns(ContractBase):
    tea: str
    diet: str
    acupoint: str
    routine: str


class WF3Portrait(ContractBase):
    """供【识人卷】渲染的动态身心画像主体（写入 A 侧 ``user_profiles.portrait`` JSONB）。"""

    constitution: ConstitutionPortrait
    emotion_weather: str
    stress_wordcloud: list[StressWordItem] = Field(default_factory=list)
    rhythm: RhythmSummary
    care_notes: CareNotesFourColumns
    disclaimer: str = "以上内容基于日常倾谈与作息记录生成，仅作日常养生倾向参考，不作为临床医疗诊断依据。"


class WF3ConfigSuggestion(ContractBase):
    """单条非破坏性配置建议（写入 ``user_profiles.config_suggestions`` 列表，不自动改写 ``user_configs``）。"""

    field: Literal["ignore_foods", "sensitive_topics", "personality_tone", "empathy_ratio"]
    action: Literal["append", "init_if_unset"] = "append"
    value: Any
    reason: str | None = None
    requires_confirm: bool = True


class WF3EvidenceItem(ContractBase):
    source: Literal["session", "star", "quiz", "biometric"]
    ref: str


class WF3Input(ContractBase):
    """WF3 入参。

    支持 A 侧用 ``{request_id, user_id, trigger, quiz?}`` 透传初见轻问卷，无需单独定义问卷子模型。
    """

    request_id: str
    user_id: str
    trigger: WF3Trigger = "star_archived"
    quiz: dict[str, Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("quiz", "quiz_answers"),
    )
    existing_portrait: WF3Portrait | None = None
    recent_stars: list[RecentStarSummary] = Field(default_factory=list)
    new_star: WF2StarPayload | None = None
    new_clues: WF2ProfileClues | None = None
    existing_memories: list[MemoryItem] = Field(default_factory=list)
    current_config: UserConfigSnapshot | None = None
    rhythm_stats: RhythmStatsInput | None = None
    client_time: datetime | None = None


class WF3ProfileResult(ContractBase):
    """WF3 输出（A 侧直接写入 ``user_profiles``；失败时返回 ``status="failed"``，跳过写库保留旧画像）。"""

    status: WorkflowStatus = "ok"
    error_code: WorkflowErrorCode | None = None
    retryable: bool = False
    portrait: WF3Portrait | None = None
    config_suggestions: list[WF3ConfigSuggestion] = Field(default_factory=list)
    memories: list[MemoryItem] = Field(default_factory=list)
    evidence: list[WF3EvidenceItem] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utcnow)
