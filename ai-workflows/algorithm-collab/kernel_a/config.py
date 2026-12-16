# -*- coding: utf-8 -*-
"""
A 侧（理解与证据内核）统一配置与标定参数模型。

所有融合权重、生理基线、时间半衰期、冲突阈值与就绪度门槛均集中定义于此，
支持：
1. FusionConfig.default()：基于文献常模的默认参数（用于消融实验基线）；
2. FusionConfig.load_calibrated()：加载 #8 标定实验产出的 calibrated_params.json；
3. 完整 JSON 序列化/反序列化，确保标定过程与线上推理 100% 可复现。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Optional

from pydantic import BaseModel, Field

KERNEL_A_DIR = Path(__file__).resolve().parent
CALIBRATED_PARAMS_PATH = KERNEL_A_DIR / "calibrated_params.json"


class D1EmotionParams(BaseModel):
    """d1 情绪感受融合参数（Russell 1980 效价-唤醒环形模型）。"""
    type_weights: Dict[str, float] = Field(default_factory=lambda: {
        "emotion_voice": 1.00,
        "emotion_text": 0.95,
        "nine_dim_mood": 0.85,
        "expression_frame": 0.50,
        "gaze_posture": 0.32,
        "imagery_match": 0.35,
    })
    negative_valence_threshold: float = -0.10
    strong_negative_threshold: float = -0.50
    positive_valence_threshold: float = 0.25
    high_arousal_threshold: float = 0.68
    mid_arousal_threshold: float = 0.45


class D2StressParams(BaseModel):
    """d2 压力与恢复参数（Task Force 1996 HRV + Thayer 2012 + 努力-恢复模型）。"""
    hr_rest: float = 65.0
    hr_high: float = 120.0
    rmssd_low: float = 15.0
    rmssd_high: float = 85.0
    w_hr: float = 0.42
    w_hrv: float = 0.33
    w_stress: float = 0.30
    w_subjective: float = 0.38
    high_load_threshold: float = 0.68
    moderate_load_threshold: float = 0.45


class D3SleepParams(BaseModel):
    """d3 睡眠与节律参数（Buysse 2014 睡眠健康 + Wittmann 2006 社会时差）。"""
    sleep_need_min: float = 450.0       # 7.5h 成人推荐基线
    sleep_min_floor: float = 180.0      # 3h 下界
    efficiency_floor: float = 60.0      # %
    efficiency_ceil: float = 95.0       # %
    ideal_deep_rem_ratio: float = 0.42  # 深睡 + REM 合计理想占比
    w_duration: float = 0.50
    w_efficiency: float = 0.25
    w_architecture: float = 0.25
    w_regularity: float = 0.15
    debt_threshold: float = 0.48
    well_rested_threshold: float = 0.72


class D4EnergyParams(BaseModel):
    """d4 精力与疲劳参数（SF-36 Vitality + 活动/久坐代理）。"""
    steps_1h_target: float = 500.0
    steps_day_target: float = 6000.0
    sedentary_1h_limit: float = 60.0
    activity_baseline_floor: float = 0.34
    w_steps_in_activity: float = 0.52
    w_vas: float = 0.50
    w_activity: float = 0.35
    w_text: float = 0.38
    low_energy_threshold: float = 0.45
    energetic_threshold: float = 0.70


class D6EngagementParams(BaseModel):
    """d6 兴趣与投入参数（PERMA Engagement / Flow 心流模型）。"""
    high_threshold: float = 0.68
    moderate_threshold: float = 0.40


class ConflictParams(BaseModel):
    """#3 多源冲突判定与只发问不裁决阈值。"""
    intra_thresholds: Dict[str, float] = Field(default_factory=lambda: {
        "d1": 0.55,
        "d2": 0.35,
        "d3": 0.35,
        "d4": 0.35,
        "d6": 0.40,
    })
    d1_arousal_conflict_diff: float = 0.52
    mind_body_stress_min: float = 0.70
    mind_body_calm_valence_min: float = 0.05
    mind_body_calm_arousal_max: float = 0.48
    min_confidence_for_conflict: float = 0.35
    conflict_confidence_factor: float = 0.55


class SafetyParams(BaseModel):
    """安全阀体征极值与分级阈值（仅安全分流，非临床诊断）。"""
    critical_hr_high: float = 150.0
    critical_hr_low: float = 40.0
    warning_hr_high: float = 130.0
    warning_hr_low: float = 46.0
    critical_spo2_low: float = 90.0
    warning_spo2_low: float = 94.0


class FusionConfig(BaseModel):
    """A 侧内核总配置（含 #2 可信度、#3 冲突、#1 融合、#8 标定参数）。"""
    config_version: str = "1.0-default"
    supported_schema_major: int = 1

    # #2 证据可信度打分参数
    missing_confidence_floor: float = Field(default=0.05, ge=0.0, le=0.25)
    min_freshness: float = Field(default=0.15, ge=0.0, le=1.0)
    consistency_agree_bonus: float = Field(default=0.05, ge=0.0, le=0.25)
    consistency_conflict_penalty: float = Field(default=0.65, ge=0.2, le=1.0)

    source_modality_weights: Dict[str, float] = Field(default_factory=lambda: {
        # 精确匹配：source:modality:type
        "watch:physio:heart_rate": 0.96,
        "watch:physio:hrv": 0.94,
        "watch:physio:sleep": 0.92,
        "watch:physio:stress": 0.88,
        "watch:physio:activity": 0.78,
        "app:text:emotion_text": 0.90,
        "app:text:intent": 0.90,
        "app:text:subjective_stress": 0.88,
        "app:text:fatigue_vas": 0.90,
        "app:text:red_flag": 0.96,
        "app:voice:emotion_voice": 0.88,
        "app:voice:red_flag": 0.92,
        "desk:image:gaze_posture": 0.68,
        "desk:sensor:presence": 0.82,
        # 回退匹配：source:modality
        "watch:physio": 0.90,
        "app:text": 0.88,
        "app:voice": 0.85,
        "app:image": 0.72,
        "app:behavior": 0.80,
        "desk:image": 0.68,
        "desk:sensor": 0.80,
        "desk:voice": 0.80,
        "external:behavior": 0.65,
        "external:sensor": 0.65,
        # 最终回退：modality
        "physio": 0.88,
        "text": 0.85,
        "voice": 0.82,
        "image": 0.68,
        "sensor": 0.78,
        "behavior": 0.75,
    })

    traceability_weights: Dict[str, float] = Field(default_factory=lambda: {
        "full": 1.00,       # ref + claim + value 齐全
        "no_ref": 0.92,     # 有结构化 value + claim，缺原始素材 ref
        "no_value": 0.82,   # 有 ref + claim，缺结构化 value
        "bare": 0.70,       # 既无 ref 又无 value
    })

    status_weights: Dict[str, float] = Field(default_factory=lambda: {
        "active": 1.00,
        "pending": 0.75,
        "archived": 0.45,
    })

    # 各窗口 × 维度的指数新鲜度半衰期（单位：分钟）
    half_life_minutes: Dict[str, Dict[str, float]] = Field(default_factory=lambda: {
        "instant": {
            "d1": 25.0,
            "d2": 12.0,     # 生理应激反应快（心率/压力 10-15 分钟即显著变化）
            "d3": 960.0,    # 16h：前一晚睡眠在白天依然高度有效
            "d4": 90.0,     # 1.5h
            "d5": 25.0,
            "d6": 720.0,    # 12h
            "safety": 30.0,
        },
        "today": {
            "d1": 960.0,
            "d2": 720.0,
            "d3": 1440.0,
            "d4": 720.0,
            "d5": 960.0,
            "d6": 1440.0,
            "safety": 180.0,
        },
        "7d": {
            "d1": 4320.0,
            "d2": 4320.0,
            "d3": 5760.0,
            "d4": 4320.0,
            "d5": 2880.0,
            "d6": 5760.0,
            "safety": 720.0,
        },
    })

    # 各窗口内允许纳入融合的最大年龄（单位：分钟）；超过则视作过窗证据忽略
    window_max_age_minutes: Dict[str, Dict[str, float]] = Field(default_factory=lambda: {
        "instant": {
            "d1": 120.0,
            "d2": 120.0,
            "d3": 1800.0,   # 30h 内睡眠记录均有效
            "d4": 240.0,
            "d5": 120.0,
            "d6": 1440.0,
            "safety": 120.0,
        },
        "today": {
            "d1": 1440.0,
            "d2": 1440.0,
            "d3": 2160.0,
            "d4": 1440.0,
            "d5": 1440.0,
            "d6": 2880.0,
            "safety": 1440.0,
        },
        "7d": {
            "d1": 10080.0,
            "d2": 10080.0,
            "d3": 10080.0,
            "d4": 10080.0,
            "d5": 10080.0,
            "d6": 10080.0,
            "safety": 10080.0,
        },
    })

    readiness_min_confidence: Dict[str, float] = Field(default_factory=lambda: {
        "d1": 0.25,
        "d2": 0.25,
        "d3": 0.25,
        "d4": 0.25,
        "d5": 0.25,
        "d6": 0.25,
    })

    d1: D1EmotionParams = Field(default_factory=D1EmotionParams)
    d2: D2StressParams = Field(default_factory=D2StressParams)
    d3: D3SleepParams = Field(default_factory=D3SleepParams)
    d4: D4EnergyParams = Field(default_factory=D4EnergyParams)
    d6: D6EngagementParams = Field(default_factory=D6EngagementParams)
    conflict: ConflictParams = Field(default_factory=ConflictParams)
    safety: SafetyParams = Field(default_factory=SafetyParams)

    @classmethod
    def default(cls) -> "FusionConfig":
        """返回未标定的文献先验默认配置。"""
        return cls()

    @classmethod
    def load_calibrated(cls, path: Optional[Path] = None) -> "FusionConfig":
        """加载已标定参数文件；若尚未生成则优雅回退到文献先验默认配置。"""
        target = Path(path) if path is not None else CALIBRATED_PARAMS_PATH
        if target.is_file():
            raw = json.loads(target.read_text(encoding="utf-8"))
            params_dict = raw.get("config", raw)
            return cls.model_validate(params_dict)
        return cls.default()

    def save_to_file(self, path: Optional[Path] = None, metadata: Optional[dict] = None) -> Path:
        target = Path(path) if path is not None else CALIBRATED_PARAMS_PATH
        payload = {
            "metadata": metadata or {},
            "config": self.model_dump(mode="json"),
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    def get_source_weight(self, source: str, modality: str, ev_type: str) -> float:
        for key in (f"{source}:{modality}:{ev_type}", f"{source}:{modality}", modality):
            if key in self.source_modality_weights:
                return self.source_modality_weights[key]
        return 0.70

    def get_half_life(self, window: str, dim: str) -> float:
        win_map = self.half_life_minutes.get(window) or self.half_life_minutes["instant"]
        return win_map.get(dim, 60.0)

    def get_max_age(self, window: str, dim: str) -> float:
        win_map = self.window_max_age_minutes.get(window) or self.window_max_age_minutes["instant"]
        return win_map.get(dim, 240.0)
