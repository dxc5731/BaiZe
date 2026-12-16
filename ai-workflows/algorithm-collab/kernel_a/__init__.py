# -*- coding: utf-8 -*-
"""
A 侧：理解与证据内核（kernel_a）统一出口。

严格对齐冻结契约 v1.0（design/接口与数据/接口契约-冻结版.md §4）的三大对外函数：
- score_confidence(ev: Evidence) -> float               (#2 证据可信度打分)
- resolve_conflicts(ev_list: List[Evidence]) -> Dict    (#3 多源冲突判定 + 只发问不裁决)
- fuse_to_snapshot(user_id, ev_list, window="instant") -> StateSnapshot  (#1 + #8 六维融合)

规则：仅通过 shared.models.Evidence 与 shared.models.StateSnapshot 与 B 侧通信。
"""
from __future__ import annotations

import sys
from pathlib import Path

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from .confidence import ConfidenceBreakdown, explain_confidence, score_confidence
from .config import CALIBRATED_PARAMS_PATH, FusionConfig
from .conflict import resolve_conflicts
from .fusion import FusionReport, fuse_to_snapshot, fuse_with_report
from .legacy_bridge import (
    map_contract_risk_to_legacy,
    map_legacy_risk_to_contract,
    nine_dim_to_evidences,
    situation_to_evidences,
)

__all__ = [
    # 冻结契约核心函数
    "score_confidence",
    "resolve_conflicts",
    "fuse_to_snapshot",
    # 扩展与可解释性接口
    "explain_confidence",
    "fuse_with_report",
    "ConfidenceBreakdown",
    "FusionReport",
    "FusionConfig",
    "CALIBRATED_PARAMS_PATH",
    # 原九维内核桥接
    "nine_dim_to_evidences",
    "situation_to_evidences",
    "map_legacy_risk_to_contract",
    "map_contract_risk_to_legacy",
]
