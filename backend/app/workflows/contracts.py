"""A <-> B 工作流契约模型（WF1 / WF2 / WF3）。

设计原则：
1. 字段只增不改：所有模型统一配置 ``extra="ignore"``，未知新增字段不会触发校验报错；
2. 100% 无状态：B 侧只消费纯 Pydantic 对象并产出结构化事件 / 结果，绝不接触数据库 Session 或写 SQL；
3. 枚举对齐：四象、28 星宿、五志、六色与长期记忆类型严格对齐 ``design/接口与数据/数据对象草案.md``，
   ``Memory.status`` 对齐后端现网模型（``active | archived``），``text_delta`` 正文字段对齐现网 SSE（``text``）。
"""

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONTRACT_VERSION = "1.0.0-rc1"

# 推荐超时阈值（秒）：B 内部先做超时与兜底，A 外层可略大于此值做最后保险
WF1_FIRST_TOKEN_TIMEOUT_SECONDS = 10
WF1_TOTAL_TIMEOUT_SECONDS = 30
WF2_TIMEOUT_SECONDS = 25
WF3_TIMEOUT_SECONDS = 30

# ============================================================================
# 基础类型与冻结枚举
# ============================================================================

ChannelType = Literal["app", "device"]
TriggerSource = Literal["chat", "silent_comfort", "reminder_reply", "hd_capture_followup"]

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
ExpressionType = Literal["happy", "proud", "empathetic", "calm", "thinking", "sleepy"]
RiskLevel = Literal["low", "medium", "high"]

MemoryType = Literal["repeated_event", "ongoing_stress", "explicit_preference", "ongoing_goal"]
MemoryStatus = Literal["active", "archived"]

ControlCommandType = Literal["command.display", "command.voice", "command.light"]
ControlCommandPriority = Literal["low", "normal", "high"]
VisionPrivacyAction = Literal["none", "close", "open"]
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
    type: MemoryType
    content: str = Field(min_length=1)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    status: MemoryStatus = "active"
    evidence: dict[str, Any] | None = None

    @field_validator("type", mode="before")
    @classmethod
    def _normalize_memory_type(cls, value: Any) -> Any:
        # 兼容历史写法 "preference"，统一归一为冻结枚举 "explicit_preference"
        if value == "preference":
            return "explicit_preference"
        return value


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


# ============================================================================
# WF1：实时多模态陪伴与调理对话（流式 AsyncIterator[WF1Event]）
# ============================================================================


class WF1Input(ContractBase):
    request_id: str
    user_id: str
    session_id: str
    message: str = ""
    channel: ChannelType = "app"
    is_guest: bool = False
    trigger_source: TriggerSource = "chat"
    history: list[HistoryMessage] = Field(default_factory=list)
    memories: list[MemoryItem] = Field(default_factory=list)
    config: UserConfigSnapshot | None = None
    device_context: DeviceContext | None = None
    star_context: StarContext | None = None
    portrait_summary: dict[str, Any] | None = None
    multimodal: MultimodalInput | None = None
    client_time: datetime | None = None


class WF1EventBase(ContractBase):
    """WF1 流式事件公共方法，方便 A 侧直接转为 SSE dict。"""

    event: str

    def to_sse_item(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "data": self.model_dump(mode="json", exclude={"event"}),
        }


class WF1MetaEvent(WF1EventBase):
    event: Literal["meta"] = "meta"
    request_id: str
    session_id: str
    model: str = "baize-wf1"
    started_at: datetime = Field(default_factory=utcnow)


class WF1TextDeltaEvent(WF1EventBase):
    event: Literal["text_delta"] = "text_delta"
    request_id: str
    # 对齐现网 messages.py 与 API契约.md 的字段名 `text`
    text: str


class WF1ControlCmdEvent(WF1EventBase):
    event: Literal["control_cmd"] = "control_cmd"
    request_id: str
    command_type: ControlCommandType
    payload: dict[str, Any] = Field(default_factory=dict)
    ttl_seconds: int = Field(default=30, ge=1, le=300)
    priority: ControlCommandPriority = "normal"


class WF1ExtractedReminder(ContractBase):
    trigger_time: datetime
    text: str = Field(min_length=1)
    type: Literal["strong", "surprise"] = "strong"


class WF1SideEffects(ContractBase):
    """对话中顺带捕捉的隐式控制意图，由 A 侧决定落库与硬件同步。"""

    rename_wake_word: str | None = None
    extracted_reminder: WF1ExtractedReminder | None = None
    vision_privacy_action: VisionPrivacyAction = "none"
    audio_track_code: AudioTrackCode | None = None
    need_hd_capture: bool = False


class WF1ResponseMetaEvent(WF1EventBase):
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
    side_effects: WF1SideEffects | None = None
    finished_at: datetime = Field(default_factory=utcnow)


class WF1ErrorEvent(WF1EventBase):
    event: Literal["error"] = "error"
    request_id: str
    code: WorkflowErrorCode
    message: str
    retryable: bool = True
    partial: bool = False


WF1Event = Annotated[
    WF1MetaEvent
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


class WF2CareNote(ContractBase):
    tea_suggestion: str | None = None
    acupoint_code: str | None = None
    avg_heart_rate_bpm: int | None = None
    late_night_flag: bool = False


class WF2ProfileClues(ContractBase):
    stress_keywords: list[str] = Field(default_factory=list)
    suggested_ignore_foods: list[str] = Field(default_factory=list)
    habit_clues: list[str] = Field(default_factory=list)


class WF2StarPayload(ContractBase):
    """凝星结果主体。

    说明：
    - ``id`` 由 A 侧落库生成（``stars`` 表无 ``code`` 字段）；
    - ``original_locked`` 建议由 A 侧直接从 ``messages`` 表拼接锁死，不依赖大模型复述原文。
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
    care_note: WF2CareNote | None = None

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
    memory_updates: list[MemoryItem] = Field(default_factory=list)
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
    """供【识人卷】渲染的动态身心画像主体（建议 A 侧存 JSONB）。"""

    constitution: ConstitutionPortrait
    emotion_weather: str
    stress_wordcloud: list[StressWordItem] = Field(default_factory=list)
    rhythm: RhythmSummary
    care_notes: CareNotesFourColumns
    disclaimer: str = "以上内容基于日常倾谈与作息记录生成，仅作日常养生倾向参考，不作为临床医疗诊断依据。"


class WF3ConfigSuggestions(ContractBase):
    """非破坏性配置建议：不直接覆盖用户在【洞天】手动修改的唤醒词、免打扰与语调。"""

    suggested_ignore_foods: list[str] = Field(default_factory=list)
    suggested_sensitive_topics: list[str] = Field(default_factory=list)
    initial_personality_tone: str | None = None
    initial_empathy_ratio: int | None = Field(default=None, ge=0, le=100)


class WF3EvidenceItem(ContractBase):
    source: Literal["session", "star", "quiz", "biometric"]
    ref: str


class WF3Input(ContractBase):
    request_id: str
    user_id: str
    trigger: WF3Trigger = "star_archived"
    existing_portrait: WF3Portrait | None = None
    quiz_answers: dict[str, Any] | None = None
    recent_stars: list[RecentStarSummary] = Field(default_factory=list)
    new_star: WF2StarPayload | None = None
    new_clues: WF2ProfileClues | None = None
    existing_memories: list[MemoryItem] = Field(default_factory=list)
    current_config: UserConfigSnapshot | None = None
    rhythm_stats: RhythmStatsInput | None = None
    client_time: datetime | None = None


class WF3ProfileResult(ContractBase):
    status: WorkflowStatus = "ok"
    error_code: WorkflowErrorCode | None = None
    retryable: bool = False
    portrait: WF3Portrait | None = None
    config_suggestions: WF3ConfigSuggestions | None = None
    memories: list[MemoryItem] = Field(default_factory=list)
    evidence: list[WF3EvidenceItem] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utcnow)
