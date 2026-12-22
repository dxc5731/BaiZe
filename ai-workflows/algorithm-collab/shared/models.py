# -*- coding: utf-8 -*-
"""
共享数据模型（单一真相源 / Single Source of Truth）
A、B 两边都必须 import 本文件，禁止各自定义 Evidence / StateSnapshot。

依赖：pydantic>=2（项目用 FastAPI，必然已有）。
契约对应：设计/接口契约-冻结版.md（v1.0）。
改字段 = 改契约，必须双方同意并升 SCHEMA_VERSION。
"""
from __future__ import annotations
from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.1"


class Dim(str, Enum):
    """状态维度：d1~d6 + 安全阀"""
    d1 = "d1"      # 情绪感受
    d2 = "d2"      # 压力与恢复
    d3 = "d3"      # 睡眠与节律
    d4 = "d4"      # 精力与疲劳
    d5 = "d5"      # 需求与意图
    d6 = "d6"      # 兴趣与投入
    safety = "safety"


class Source(str, Enum):
    watch = "watch"
    app = "app"
    desk = "desk"
    external = "external"


class Modality(str, Enum):
    text = "text"
    voice = "voice"
    image = "image"
    physio = "physio"
    sensor = "sensor"
    behavior = "behavior"


class ConsentScope(str, Enum):
    full = "full"
    local_only = "local_only"
    deletable = "deletable"


class EvidenceStatus(str, Enum):
    active = "active"
    archived = "archived"
    pending = "pending"


class Producer(str, Enum):
    """谁产出的证据，便于联调排查"""
    A = "A"
    B = "B"
    device = "device"
    legacy = "legacy"


class RiskLevel(str, Enum):
    normal = "normal"
    warning = "warning"
    critical = "critical"


class Evidence(BaseModel):
    """契约一：证据条目。一切感知输出统一成它。"""
    evidence_id: str
    user_id: str
    ts: str                                   # ISO-8601 东八区
    source: Source
    modality: Modality
    type: str                                 # 如 emotion_text / heart_rate / gaze_posture / red_flag
    dimension: Dim
    claim: str
    value: Optional[dict] = None              # 结构化数值，按 type 约定
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    ref: Optional[str] = None                 # 原始素材引用（可追溯）
    consent_scope: ConsentScope = ConsentScope.full
    status: EvidenceStatus = EvidenceStatus.active
    producer: Producer = Producer.legacy
    schema_version: str = SCHEMA_VERSION
    created_at: Optional[str] = None
    is_demo: bool = False
    signal_quality: float | None = Field(default=None, ge=0, le=1)
    window_sec: int | None = Field(default=None, gt=0)
    parent_evidence_ids: list[str] = Field(default_factory=list)


class DimState(BaseModel):
    """单维度状态"""
    value: Optional[float] = None
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    label: Optional[str] = None
    evidence_ids: List[str] = Field(default_factory=list)


class StateSnapshot(BaseModel):
    """契约二：状态快照。A 产出，B 只读。"""
    snapshot_id: str
    user_id: str
    ts: str
    window: str = "instant"                   # instant / today / 7d
    d1: Optional[DimState] = None
    d2: Optional[DimState] = None
    d3: Optional[DimState] = None
    d4: Optional[DimState] = None
    d5: Optional[DimState] = None
    d6: Optional[DimState] = None
    risk_level: RiskLevel = RiskLevel.normal
    readiness: Optional[Dict[str, bool]] = None      # {"d1": True, ...}
    evidence_ids: List[str] = Field(default_factory=list)
    schema_version: str = SCHEMA_VERSION
    produced_at: Optional[str] = None


# ------------------------------------------------------------------
# 联调/兜底小工具（可选，双方共用，避免各写一套）
# ------------------------------------------------------------------
def empty_dim() -> DimState:
    """无数据维度：value/confidence 为 None，就绪度 false。"""
    return DimState(value=None, confidence=None, evidence_ids=[])


def is_ready(dim: Optional[DimState]) -> bool:
    """某维度是否具备下结论就绪度（有值且有置信度）。"""
    return bool(dim and dim.value is not None and dim.confidence is not None)


if __name__ == "__main__":
    # 冒烟测试：能被正确构造、序列化
    import json
    ev = Evidence(
        evidence_id="evt_demo_001", user_id="u_1024",
        ts="2026-12-14T09:05:00+08:00", source=Source.app,
        modality=Modality.voice, type="emotion_voice", dimension=Dim.d1,
        claim="语速偏快、音高偏高，唤醒度偏高",
        value={"valence": -0.2, "arousal": 0.78, "label": "tense"},
        confidence=0.72, ref="msg_88213_audio_clip",
        consent_scope=ConsentScope.full, producer=Producer.B,
    )
    print("Evidence OK:\n", ev.model_dump_json(indent=2))
    snap = StateSnapshot(
        snapshot_id="ss_demo_001", user_id="u_1024",
        ts="2026-12-14T09:05:00+08:00", window="instant",
        d1=DimState(value=-0.2, confidence=0.7, label="tense", evidence_ids=[ev.evidence_id]),
        risk_level=RiskLevel.normal,
    )
    print("StateSnapshot OK:\n", snap.model_dump_json(indent=2))
