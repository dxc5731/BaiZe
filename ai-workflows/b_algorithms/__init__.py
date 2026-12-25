# -*- coding: utf-8 -*-
"""B 侧算法包（感知与交互决策）—— 四项待办算法：
#4 观看姿态推断、#5 意象共鸣匹配、#6 主动干预模式策略、#7 红旗多模态融合。

接在 A 分支 feat/a-side-v1 上；数据结构沿用《接口契约-冻结版》：
Evidence / StateSnapshot（本文件为契约的代码版，单一真相源）。
"""
from .models import (  # noqa: F401
    SCHEMA_VERSION,
    Dim, Source, Modality, ConsentScope, EvidenceStatus, Producer, RiskLevel,
    Evidence, DimState, StateSnapshot, empty_dim, is_ready,
)
from .gaze_posture import (  # noqa: F401
    POSTURES, MODEL_NAME as GAZE_MODEL_NAME,
    extract_features, classify_posture_features, infer_gaze_posture,
    evaluate_posture_accuracy,
)
from .imagery_resonance import (  # noqa: F401
    POSTURE_AFFECT, state_affect, match_imagery, load_photo_library,
)
from .timing_gate import (  # noqa: F401
    InterventionMode, InterventionType, Channel, DEFAULT_INTERVENTION_MODE,
    MAX_INTERVENTIONS_24H, score_state_need, decide_intervention, can_intervene,
)
from .red_flag_fusion import (  # noqa: F401
    detect_red_flag,
)

__all__ = [
    "SCHEMA_VERSION", "Dim", "Source", "Modality", "ConsentScope",
    "EvidenceStatus", "Producer", "RiskLevel", "Evidence", "DimState",
    "StateSnapshot", "empty_dim", "is_ready",
    "POSTURES", "GAZE_MODEL_NAME", "extract_features", "classify_posture_features",
    "infer_gaze_posture", "evaluate_posture_accuracy",
    "POSTURE_AFFECT", "state_affect", "match_imagery", "load_photo_library",
    "DEFAULT_INTERVENTION_MODE", "InterventionMode", "InterventionType",
    "Channel", "MAX_INTERVENTIONS_24H", "score_state_need",
    "decide_intervention", "can_intervene",
    "detect_red_flag",
]
