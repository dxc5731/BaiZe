# -*- coding: utf-8 -*-
"""B 侧 #5 意象共鸣匹配（当前状态 ↔ 旧照片姿态 → 候选 Evidence）。

思路：把「当前状态」和「照片的观看姿态」都映射到效价-唤醒二维，
用高斯相似度算共鸣分；高于阈值才返回，按分排序取 top_k。
- 状态来自 A 的 StateSnapshot（d1 的 value=效价，label→唤醒）；
- 照片姿态来自 manifest 的 expected_posture（或 #4 推断结果）。
"""
from __future__ import annotations
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .models import Evidence, Dim, Source, Modality, ConsentScope, Producer, StateSnapshot

# 姿态 → (效价, 唤醒) 的落点
POSTURE_AFFECT: Dict[str, Tuple[float, float]] = {
    "quiet": (-0.10, 0.20),
    "focused": (0.15, 0.55),
    "open": (0.55, 0.45),
    "hurried": (-0.25, 0.80),
    "farewell": (0.25, 0.35),
}

# d1.label → 唤醒度（无 label 时用 0.5 中性）
LABEL_AROUSAL: Dict[str, float] = {
    "tense": 0.75, "anxious": 0.70, "angry": 0.80, "excited": 0.70, "panic": 0.90,
    "calm": 0.25, "relaxed": 0.25, "content": 0.45, "satisfied": 0.40,
    "sad": 0.30, "low": 0.25, "fatigued": 0.35, "tired": 0.30, "down": 0.25,
    "uncertain": 0.50, "neutral": 0.40,
}

DEFAULT_SIGMA = 0.55      # 相似度带宽
DEFAULT_THRESHOLD = 0.55  # 共鸣分阈值
DEFAULT_TOP_K = 3


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def state_affect(snapshot: StateSnapshot) -> Tuple[float, float]:
    """从快照提取 (效价, 唤醒)。d1.value=效价(-1..1)；d1.label→唤醒。"""
    v = 0.0
    a = 0.5
    d1 = snapshot.d1
    if d1 is not None:
        if d1.value is not None:
            v = max(-1.0, min(1.0, float(d1.value)))
        if d1.label and d1.label.lower() in LABEL_AROUSAL:
            a = LABEL_AROUSAL[d1.label.lower()]
        elif d1.value is not None and d1.label is None:
            # 无 label 时用 |效价| 近似唤醒（正/负极端越高）
            a = 0.35 + 0.4 * min(1.0, abs(v))
    else:
        d2 = snapshot.d2
        if d2 is not None and d2.value is not None:
            a = 0.35 + 0.45 * max(0.0, min(1.0, float(d2.value)))
    return v, a


def _similarity(v1: float, a1: float, v2: float, a2: float, sigma: float = DEFAULT_SIGMA) -> float:
    d2 = (v1 - v2) ** 2 + (a1 - a2) ** 2
    return math.exp(-d2 / (2 * sigma * sigma))


def match_imagery(
    snapshot: StateSnapshot,
    photo_library: Iterable[dict],
    *,
    top_k: int = DEFAULT_TOP_K,
    threshold: float = DEFAULT_THRESHOLD,
    user_id: Optional[str] = None,
    ts: Optional[str] = None,
) -> List[Evidence]:
    """#5：按当前状态从旧照片库挑共鸣照片，返回 Evidence 列表（可能为空）。"""
    v1, a1 = state_affect(snapshot)
    uid = user_id or snapshot.user_id
    t = ts or _now()

    scored: List[Tuple[float, dict, str]] = []
    for it in photo_library:
        posture = (it.get("posture") or it.get("expected_posture") or "quiet").lower()
        tv, ta = POSTURE_AFFECT.get(posture, POSTURE_AFFECT["quiet"])
        s = _similarity(v1, a1, tv, ta)
        if s >= threshold:
            scored.append((s, it, posture))
    scored.sort(key=lambda x: x[0], reverse=True)

    out: List[Evidence] = []
    for rank, (s, it, posture) in enumerate(scored[:top_k], start=1):
        pid = it.get("photo_id") or it.get("file") or f"img{rank}"
        out.append(Evidence(
            evidence_id=f"evt_imagery_{pid}_{_safe_ts(t)}",
            user_id=uid,
            ts=t,
            source=Source.app,
            modality=Modality.image,
            type="imagery_match",
            dimension=Dim.d1,
            claim=f"共鸣照片 {pid}（姿态 {posture}，相似度 {s:.2f}）",
            value={
                "photo_id": pid,
                "file": it.get("file"),
                "posture": posture,
                "score": round(s, 3),
                "rank": rank,
                "state_affect": [round(v1, 3), round(a1, 3)],
            },
            confidence=round(s, 3),
            ref=it.get("file"),
            consent_scope=ConsentScope.full,
            producer=Producer.B,
            created_at=t,
        ))
    return out


def load_photo_library(manifest_path: str, images_root: Optional[str] = None) -> List[dict]:
    """读 manifest.json 得到照片库；posture 取自 expected_posture（真实运行时可用 #4 推断覆盖）。"""
    mp = Path(manifest_path)
    data = json.loads(mp.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("items", [])
    root = Path(images_root) if images_root else mp.resolve().parent
    lib: List[dict] = []
    for it in items:
        entry = dict(it)
        entry["posture"] = (it.get("posture") or it.get("expected_posture") or "quiet").lower()
        f = it.get("file")
        if f:
            p = root / f
            entry["resolved_file"] = str(p)
            entry["exists"] = p.exists()
        lib.append(entry)
    return lib


def _safe_ts(ts: str) -> str:
    return ts.replace(":", "").replace("-", "").replace("+", "")
