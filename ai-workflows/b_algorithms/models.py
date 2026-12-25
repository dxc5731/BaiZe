# -*- coding: utf-8 -*-
"""契约模型（Evidence / StateSnapshot）的代码版——对应《接口契约-冻结版 v1.0》。

- 与 shared/models.py 保持同一字段语义；改字段=改契约，须双方同意 + 升 SCHEMA_VERSION。
- 依赖 pydantic>=2（项目已有）。
"""
from __future__ import annotations
from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"


class Dim(str, Enum):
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
    ts: str
    source: Source
    modality: Modality
    type: str
    dimension: Dim
    claim: str
    value: Optional[dict] = None
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    ref: Optional[str] = None
    consent_scope: ConsentScope = ConsentScope.full
    status: EvidenceStatus = EvidenceStatus.active
    producer: Producer = Producer.legacy
    schema_version: str = SCHEMA_VERSION
    created_at: Optional[str] = None


class DimState(BaseModel):
    value: Optional[float] = None
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    label: Optional[str] = None
    evidence_ids: List[str] = Field(default_factory=list)


class StateSnapshot(BaseModel):
    """契约二：状态快照。A 产出，B 只读。"""
    snapshot_id: str
    user_id: str
    ts: str
    window: str = "instant"
    d1: Optional[DimState] = None
    d2: Optional[DimState] = None
    d3: Optional[DimState] = None
    d4: Optional[DimState] = None
    d5: Optional[DimState] = None
    d6: Optional[DimState] = None
    risk_level: RiskLevel = RiskLevel.normal
    readiness: Optional[Dict[str, bool]] = None
    evidence_ids: List[str] = Field(default_factory=list)
    schema_version: str = SCHEMA_VERSION
    produced_at: Optional[str] = None


def empty_dim() -> DimState:
    return DimState(value=None, confidence=None, evidence_ids=[])


def is_ready(dim: Optional[DimState]) -> bool:
    return bool(dim and dim.value is not None and dim.confidence is not None)
