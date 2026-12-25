# -*- coding: utf-8 -*-
"""B 侧 #7 红旗多模态融合（文本 / 语音 / 体征 → safety 证据）。

复用后端 `app.workflows.safety.assess_safety` 处理**文本**红旗（已有实现）；
本模块新增：把**语音声学线索**与**生理体征**（心率骤高/血氧过低/急症标记）纳入融合，
输出一条 dimension=safety、type=red_flag 的 Evidence，供 A 的快照与熔断使用。
（仅作风险信号，不构成诊断。）
"""
from __future__ import annotations
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from .models import Evidence, Dim, Source, Modality, ConsentScope, Producer

# 尝试复用后端的文本红旗实现
_REPO = Path(__file__).resolve().parents[2]
_BACKEND = _REPO / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
try:
    from app.workflows.safety import assess_safety  # type: ignore
except Exception:  # pragma: no cover - 后端不可导入时降级
    assess_safety = None

_FALLBACK_SELFHARM = (
    "不想活", "活不下去", "想死", "自杀", "轻生", "结束生命", "割腕",
    "伤害自己", "活着没意思", "kill myself", "suicidal", "end my life",
)


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _mod(e: Evidence) -> str:
    return getattr(e.modality, "value", e.modality)


def _text_signal(evs: List[Evidence]) -> Optional[dict]:
    chunks: List[str] = []
    for e in evs:
        if _mod(e) in ("text", "voice") or e.type in ("emotion_text", "intent", "message", "red_flag_text"):
            claim = e.claim or ""
            v = e.value if isinstance(e.value, dict) else {}
            txt = v.get("text") if isinstance(v.get("text"), str) else ""
            chunks.append((claim + " " + txt).strip())
    text = " ".join(c for c in chunks if c).strip()
    if not text:
        return None
    if assess_safety is not None:
        a = assess_safety(text)
        lvl = getattr(a.risk_level, "value", a.risk_level)
        if lvl == "high":
            return {"level": "critical", "category": getattr(a, "category", None),
                    "reason": getattr(a, "reason", None)}
        if lvl == "medium":
            return {"level": "warning", "reason": getattr(a, "reason", None)}
        return None
    low = text.lower()
    if any(k in low for k in _FALLBACK_SELFHARM):
        return {"level": "critical", "reason": "fallback_keyword"}
    return None


def _voice_signal(evs: List[Evidence]) -> float:
    best = 0.0
    for e in evs:
        if _mod(e) != "voice":
            continue
        v = e.value if isinstance(e.value, dict) else {}
        cues = []
        for k in ("instability", "tremor", "distress", "panic", "speech_pressure", "arousal"):
            try:
                cues.append(float(v.get(k, 0) or 0))
            except (TypeError, ValueError):
                pass
        if cues:
            best = max(best, min(1.0, max(cues)))
    return best


def _physio_signal(evs: List[Evidence]) -> tuple[float, List[str]]:
    score = 0.0
    reasons: List[str] = []
    sustained_hr = 0
    for e in evs:
        v = e.value if isinstance(e.value, dict) else {}
        if not v:
            continue
        hr = v.get("hr", v.get("heart_rate"))
        try:
            hr = float(hr) if hr is not None else None
        except (TypeError, ValueError):
            hr = None
        if hr is not None and hr >= 150:
            score = max(score, 0.8)
            reasons.append(f"hr={hr:g}")
        elif hr is not None and hr >= 120:
            sustained_hr += 1
        spo2 = v.get("spo2")
        try:
            spo2 = float(spo2) if spo2 is not None else None
        except (TypeError, ValueError):
            spo2 = None
        if spo2 is not None and spo2 <= 90:
            score = max(score, 0.9)
            reasons.append(f"spo2={spo2:g}")
        if v.get("emergency"):
            score = max(score, 0.9)
            reasons.append("emergency_flag")
    if sustained_hr >= 2:
        score = max(score, 0.85)
        reasons.append(f"hr_sustained={sustained_hr}")
    return score, reasons


def detect_red_flag(
    evs: List[Evidence],
    *,
    user_id: Optional[str] = None,
    ts: Optional[str] = None,
    evidence_id: Optional[str] = None,
) -> Optional[Evidence]:
    """#7：多模态红旗融合。命中返回 safety Evidence，否则 None。"""
    if not evs:
        return None
    uid = user_id or evs[0].user_id
    t = ts or _now()

    text = _text_signal(evs)
    voice = _voice_signal(evs)
    physio, preasons = _physio_signal(evs)

    level: Optional[str] = None
    signals: List[str] = []
    conf = 0.0

    if text and text.get("level") == "critical":
        level = "critical"
        signals.append("text:" + str(text.get("reason") or text.get("category")))
        conf = 0.92
    elif physio >= 0.8:
        level = "critical"
        signals.append("physio:" + ",".join(preasons) if preasons else f"physio:{physio:.2f}")
        conf = 0.82
    else:
        score = 0.0
        if text and text.get("level") == "warning":
            score += 0.35
            signals.append("text:medium")
        if voice >= 0.7:
            score += 0.45
            signals.append(f"voice:{voice:.2f}")
        if physio >= 0.55:
            score += 0.5
            signals.append("physio:" + ",".join(preasons) if preasons else f"physio:{physio:.2f}")
        if score >= 0.8:
            level = "critical"
        elif score >= 0.45:
            level = "warning"
        conf = min(0.9, 0.4 + score * 0.5) if level else 0.0

    if not level:
        return None

    return Evidence(
        evidence_id=evidence_id or f"evt_redflag_{_safe_ts(t)}",
        user_id=uid,
        ts=t,
        source=Source.app,
        modality=Modality.sensor,
        type="red_flag",
        dimension=Dim.safety,
        claim=f"多模态红旗（{level}）：{'; '.join(signals)}",
        value={"level": level, "signals": signals,
               "voice_score": round(voice, 3), "physio_score": round(physio, 3),
               "text": text},
        confidence=round(max(0.5, min(0.95, conf)), 3),
        ref=None,
        consent_scope=ConsentScope.full,
        producer=Producer.B,
        created_at=t,
    )


def _safe_ts(ts: str) -> str:
    return ts.replace(":", "").replace("-", "").replace("+", "")
