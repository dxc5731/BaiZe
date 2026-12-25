# -*- coding: utf-8 -*-
"""B 侧 #4 观看姿态推断（图片 → Evidence / dimension=d1, type=gaze_posture）。

基线实现 = 图像启发式特征（亮度/对比/饱和/边缘密度/留白/色温/对称）→ 姿态标签。
接口保持可替换：以后可把 classify_posture_features 换成视觉大模型(VLM)，其余契约不变。
姿态枚举：quiet / focused / open / hurried / farewell（B 侧可扩展，需同步 manifest）。
"""
from __future__ import annotations
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

from .models import Evidence, Dim, Source, Modality, ConsentScope, Producer

MODEL_NAME = "heuristic-posture-v0.1"
POSTURES = ("quiet", "focused", "open", "hurried", "farewell")


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def extract_features(image_ref: str) -> Dict[str, float]:
    """从图片提取启发式特征（0~1 量纲，便于校准）。"""
    from PIL import Image
    import numpy as np

    im = Image.open(image_ref).convert("RGB").resize((256, 256))
    arr = np.asarray(im, dtype=np.float32) / 255.0
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    brightness = float(luma.mean())
    contrast = float(luma.std())
    mx = arr.max(-1)
    mn = arr.min(-1)
    sat = np.where(mx > 1e-6, (mx - mn) / np.clip(mx, 1e-6, 1.0), 0.0)
    saturation = float(sat.mean())
    gy, gx = np.gradient(luma)
    grad = np.sqrt(gx * gx + gy * gy)
    edge_density = float((grad > 0.06).mean())
    whitespace = float((luma > 0.85).mean())
    warmth = float((r - b).mean())          # 暖色倾向（-0.3~0.3）
    symmetry = float(1.0 - np.abs(luma - luma[:, ::-1]).mean())
    return {
        "brightness": round(brightness, 4),
        "contrast": round(contrast, 4),
        "saturation": round(saturation, 4),
        "edge_density": round(edge_density, 4),
        "whitespace": round(whitespace, 4),
        "warmth": round(warmth, 4),
        "symmetry": round(symmetry, 4),
    }


def _c01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def classify_posture_features(f: Dict[str, float]) -> Tuple[str, float]:
    """特征 → (姿态标签, 置信度)。纯函数，便于单测/校准。"""
    b = _c01(f.get("brightness", 0.5))
    c = _c01(f.get("contrast", 0.15) * 2.5)
    s = _c01(f.get("saturation", 0.2))
    e = _c01(f.get("edge_density", 0.2) * 2.0)
    w = _c01(f.get("whitespace", 0.1))
    wm = _c01((f.get("warmth", 0.0) + 0.3) / 0.6)

    scores = {
        "quiet": 0.40 * (1 - e) + 0.25 * (1 - s) + 0.15 * (1 - c) + 0.05 * w + 0.15 * (1 - b),
        "focused": 0.50 * e + 0.30 * c + 0.20 * (1 - abs(b - 0.5) * 2),
        "open": 0.55 * b + 0.50 * w + 0.05 * (1 - s),
        "hurried": 0.40 * e + 0.35 * s + 0.25 * c,
        "farewell": 0.55 * wm + 0.25 * (1 - b) + 0.20 * w,
    }
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_label, top_score = ranked[0]
    second_score = ranked[1][1]
    margin = max(0.0, top_score - second_score)
    conf = _c01(0.35 + 0.9 * margin)
    conf = round(max(0.30, min(0.85, conf)), 3)
    return top_label, conf


def infer_gaze_posture(
    image_ref: str,
    *,
    user_id: str = "u_unknown",
    ts: Optional[str] = None,
    source: Source = Source.desk,
    consent_scope: ConsentScope = ConsentScope.local_only,
    evidence_id: Optional[str] = None,
) -> Evidence:
    """#4：图片 → 一条 gaze_posture 证据。"""
    feats = extract_features(image_ref)
    posture, conf = classify_posture_features(feats)
    t = ts or _now()
    return Evidence(
        evidence_id=evidence_id or f"evt_gaze_{_safe_ts(t)}_{posture}",
        user_id=user_id,
        ts=t,
        source=source,
        modality=Modality.image,
        type="gaze_posture",
        dimension=Dim.d1,
        claim=f"观看姿态推断：{posture}",
        value={"posture": posture, "features": feats, "model": MODEL_NAME},
        confidence=conf,
        ref=image_ref,
        consent_scope=consent_scope,
        producer=Producer.B,
        created_at=t,
    )


def _safe_ts(ts: str) -> str:
    return ts.replace(":", "").replace("-", "").replace("+", "")


def evaluate_posture_accuracy(
    manifest_path: str,
    images_root: Optional[str] = None,
    label_key: str = "expected_posture",
) -> Dict[str, object]:
    """用 manifest 的金标准姿态做校准评测（真图缺失则跳过，不报错）。"""
    mp = Path(manifest_path)
    data = json.loads(mp.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("items", [])
    root = Path(images_root) if images_root else mp.resolve().parent
    total = correct = skipped = 0
    wrong: list = []
    for it in items:
        expected = it.get(label_key) or it.get("posture")
        if not expected:
            skipped += 1
            continue
        f = it.get("file")
        if not f:
            skipped += 1
            continue
        p = root / f
        if not p.exists():
            skipped += 1
            continue
        lab, _ = classify_posture_features(extract_features(str(p)))
        total += 1
        if lab == expected:
            correct += 1
        else:
            wrong.append({"photo_id": it.get("photo_id"), "expected": expected, "got": lab})
    acc = (correct / total) if total else None
    return {"total": total, "correct": correct, "skipped": skipped, "accuracy": acc, "wrong": wrong}
