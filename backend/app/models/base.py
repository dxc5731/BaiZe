import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


JSON_VARIANT = JSON().with_variant(JSONB, "postgresql")


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    phone: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    nickname: Mapped[str | None] = mapped_column(String(64), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 认主底库样本（仅存 URL，文件本体走 uploads 静态托管）
    face_image_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    voiceprint_url: Mapped[str | None] = mapped_column(String(255), nullable=True)

    sessions: Mapped[list["ConversationSession"]] = relationship(back_populates="user")
    messages: Mapped[list["Message"]] = relationship(back_populates="user")
    stars: Mapped[list["Star"]] = relationship(back_populates="user")
    memories: Mapped[list["Memory"]] = relationship(back_populates="user")
    reminders: Mapped[list["Reminder"]] = relationship(back_populates="user")
    user_devices: Mapped[list["UserDevice"]] = relationship(back_populates="user")
    config: Mapped["UserConfig | None"] = relationship(back_populates="user", uselist=False)


class Device(Base, TimestampMixin):
    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    device_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    online_status: Mapped[str] = mapped_column(String(16), default="offline", nullable=False)
    default_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    firmware_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pair_code_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pair_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    device_key_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)

    user_devices: Mapped[list["UserDevice"]] = relationship(back_populates="device")


class UserDevice(Base):
    __tablename__ = "user_devices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(36), ForeignKey("devices.id"), nullable=False, index=True)
    bound_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    user: Mapped[User] = relationship(back_populates="user_devices")
    device: Mapped[Device] = relationship(back_populates="user_devices")


class ConversationSession(Base, TimestampMixin):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    device_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("devices.id"), nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="app", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active_draft", nullable=False)
    source_star_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="sessions")
    messages: Mapped[list["Message"]] = relationship(back_populates="session")


class Message(Base, TimestampMixin):
    __tablename__ = "messages"
    memory_excluded: Mapped[bool] = mapped_column(default=False, server_default=false())
    is_demo: Mapped[bool] = mapped_column(default=False, server_default=false())

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(String(36), ForeignKey("sessions.id"), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    emotion_tag: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attachments: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)

    session: Mapped[ConversationSession] = relationship(back_populates="messages")
    user: Mapped[User] = relationship(back_populates="messages")


class Star(Base, TimestampMixin):
    __tablename__ = "stars"
    is_demo: Mapped[bool] = mapped_column(default=False, server_default=false())

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    session_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("sessions.id"), nullable=True)

    title: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    four_symbol: Mapped[str | None] = mapped_column(String(16), nullable=True)
    star_host: Mapped[str | None] = mapped_column(String(32), nullable=True)
    color: Mapped[str | None] = mapped_column(String(16), nullable=True)
    emotion_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    scene_tag: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tags: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="user", nullable=False)
    # 来源设备与场景图（桌搭/手帐相册使用），按需填充
    device_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    scene_images: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    star_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_archived_to_sea: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    original_locked: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 凝星结果的可选补充文本（由 WF2 产出，A 侧仅存储与展示，当前 Mock 为空）
    classic_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    care_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    user: Mapped[User] = relationship(back_populates="stars")
    session: Mapped[ConversationSession | None] = relationship()
    reviews: Mapped[list["StarReview"]] = relationship(back_populates="star")


class StarReview(Base):
    __tablename__ = "star_reviews"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    star_id: Mapped[str] = mapped_column(String(36), ForeignKey("stars.id"), nullable=False, index=True)
    new_color: Mapped[str | None] = mapped_column(String(16), nullable=True)
    new_emotion_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    new_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    star: Mapped[Star] = relationship(back_populates="reviews")


class Memory(Base, TimestampMixin):
    __tablename__ = "memories"
    is_demo: Mapped[bool] = mapped_column(default=False, server_default=false())

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)  # repeated_event / ongoing_stress / explicit_preference / ongoing_goal
    content: Mapped[str] = mapped_column(Text, nullable=False)
    importance: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(JSON_VARIANT, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)

    user: Mapped[User] = relationship(back_populates="memories")


class MemoryEdge(Base):
    """THEANINE 关系感知记忆图有向边表（src_memory_id -> dst_memory_id，保留完整演变时间线）。"""

    __tablename__ = "memory_edges"
    __table_args__ = (
        UniqueConstraint("src_memory_id", "dst_memory_id", "relation_type", name="uq_memory_edge_src_dst_rel"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    src_memory_id: Mapped[str] = mapped_column(String(36), ForeignKey("memories.id"), nullable=False, index=True)
    dst_memory_id: Mapped[str] = mapped_column(String(36), ForeignKey("memories.id"), nullable=False, index=True)
    relation_type: Mapped[str] = mapped_column(String(24), nullable=False)
    evidence_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ActionCard(Base, TimestampMixin):
    __tablename__ = "action_cards"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    state_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    timing: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration: Mapped[str | None] = mapped_column(String(32), nullable=True)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    contraindication: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    risk_level: Mapped[str] = mapped_column(String(16), default="low", nullable=False)

    feedbacks: Mapped[list["ActionFeedback"]] = relationship(back_populates="action_card")


class ActionFeedback(Base, TimestampMixin):
    __tablename__ = "action_feedbacks"
    is_demo: Mapped[bool] = mapped_column(default=False, server_default=false())

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    action_card_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("action_cards.id"), nullable=True)
    star_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("stars.id"), nullable=True)
    result: Mapped[str] = mapped_column(String(16), nullable=False)  # helpful / no_effect / unwell / skipped

    action_card: Mapped[ActionCard | None] = relationship(back_populates="feedbacks")


class UserConfig(Base, TimestampMixin):
    __tablename__ = "user_configs"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), primary_key=True)
    personality_tone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    empathy_ratio: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wake_word: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ignore_foods: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    sensitive_topics: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    dnd_start: Mapped[str | None] = mapped_column(String(8), nullable=True)
    dnd_end: Mapped[str | None] = mapped_column(String(8), nullable=True)
    care_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    dark_avoid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    vision_privacy: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    skin_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    voice_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 引星续谈：用户在星辰详情选择“留待桌面白泽续谈”时暂存，设备下次唤醒后消费清空
    pending_star_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    user: Mapped[User] = relationship(back_populates="config")


class UserProfile(Base):
    """用户画像结果（WF3 产出，A 侧只读展示，不自动写 user_configs）。"""

    __tablename__ = "user_profiles"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id"), primary_key=True
    )
    portrait: Mapped[dict[str, Any] | None] = mapped_column(JSON_VARIANT, nullable=True)
    config_suggestions: Mapped[list[Any] | None] = mapped_column(JSON_VARIANT, nullable=True)
    evidence: Mapped[list[Any] | None] = mapped_column(JSON_VARIANT, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Report(Base, TimestampMixin):
    """WF6 双风格身心健康报告（A 侧持久化 B 的无状态产出）。"""

    __tablename__ = "reports"
    is_demo: Mapped[bool] = mapped_column(default=False, server_default=false())

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    style: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    period_start: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    period_end: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), default="ok", nullable=False)
    markdown_report: Mapped[str] = mapped_column(Text, nullable=False, default="")
    medical_data: Mapped[dict[str, Any] | None] = mapped_column(JSON_VARIANT, nullable=True)
    guofeng_data: Mapped[dict[str, Any] | None] = mapped_column(JSON_VARIANT, nullable=True)
    validation: Mapped[dict[str, Any] | None] = mapped_column(JSON_VARIANT, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship()


class Reminder(Base, TimestampMixin):
    __tablename__ = "reminders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    device_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("devices.id"), nullable=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    trigger_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    related_session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    user: Mapped[User] = relationship(back_populates="reminders")


class UploadedFile(Base, TimestampMixin):
    """上传附件归属记录：用于按 user_id 隔离附件访问。"""

    __tablename__ = "uploaded_files"
    __table_args__ = (
        UniqueConstraint("kind", "filename", name="uq_uploaded_file_kind_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    filename: Mapped[str] = mapped_column(String(128), nullable=False)
    original_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    url: Mapped[str] = mapped_column(String(255), nullable=False)


class PhotoRecord(Base):
    __tablename__ = "photo_records"

    upload_id: Mapped[str] = mapped_column(ForeignKey("uploaded_files.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    analysis: Mapped[dict] = mapped_column(JSON, nullable=False)
    diary_refs: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class DailyFortune(Base, TimestampMixin):
    """每日白泽灵签缓存：每用户每天仅一支签。"""

    __tablename__ = "daily_fortunes"
    __table_args__ = (UniqueConstraint("user_id", "fortune_date", name="uq_daily_fortune_user_date"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    fortune_date: Mapped[date] = mapped_column(Date, nullable=False)
    sign_no: Mapped[str] = mapped_column(String(16), nullable=False)
    sign_title: Mapped[str] = mapped_column(String(64), nullable=False)
    sign_poem: Mapped[str] = mapped_column(Text, nullable=False)
    yi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ji: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="fallback", nullable=False)


class UserVoiceprint(Base, TimestampMixin):
    """主人声纹特征档案（隐私红线：仅存 L2 归一化特征向量，不长期保留原始音频）。"""

    __tablename__ = "user_voiceprints"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(JSON_VARIANT, nullable=False)
    sample_embeddings: Mapped[list[list[float]]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    sample_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), default="3dspeaker_campplus_zh_16k", nullable=False)
    owner_threshold: Mapped[float] = mapped_column(Float, default=0.60, nullable=False)
    guest_threshold: Mapped[float] = mapped_column(Float, default=0.42, nullable=False)

    user: Mapped[User] = relationship()


class DeviceSnapshot(Base, TimestampMixin):
    """桌搭实景镜头最近一帧：每台设备仅保留最新一张，供 App 请求/读取。"""

    __tablename__ = "device_snapshots"
    __table_args__ = (UniqueConstraint("device_id", name="uq_device_snapshot_device"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    device_id: Mapped[str] = mapped_column(String(36), ForeignKey("devices.id"), nullable=False, index=True)
    snapshot_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WearableSnapshot(Base, TimestampMixin):
    """用户最近一次穿戴/健康快照：每用户仅保留最新一份，JSON 原样存。"""

    __tablename__ = "wearable_snapshots"
    __table_args__ = (UniqueConstraint("user_id", name="uq_wearable_snapshot_user"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
