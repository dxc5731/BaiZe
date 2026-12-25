# -*- coding: utf-8 -*-
"""
samples/to_evidence.py
把 samples/ 下的手表 CSV 与对话 JSONL 转成 Evidence 列表，供 A 直接喂 fuse_to_snapshot。
运行：python samples/to_evidence.py
输出：打印数量 + 写 samples/_generated_evidence.json
"""
import sys
import json
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # 让 `shared` 可被 import
from shared.models import (  # noqa: E402
    Evidence, Dim, Source, Modality, ConsentScope, Producer,
)

USER = "u_sample"
evs = []


def _safe(ts: str) -> str:
    return ts.replace(":", "").replace("+", "").replace("-", "")


def _num(x):
    try:
        return float(x) if x not in (None, "", "NA", "null") else None
    except ValueError:
        return None


def from_watch():
    path = HERE / "watch" / "watch_timeseries_sample.csv"
    if not path.exists():
        return
    with open(path, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            ts = row["ts"]
            sid = _safe(ts)
            hr = _num(row.get("heart_rate"))
            if hr is not None:
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_hr", user_id=USER, ts=ts,
                    source=Source.watch, modality=Modality.physio, type="heart_rate",
                    dimension=Dim.d2, claim=f"心率 {int(hr)} bpm",
                    value={"hr": hr}, confidence=0.85,
                    consent_scope=ConsentScope.local_only, producer=Producer.device))
            rmssd = _num(row.get("rmssd"))
            if rmssd is not None:
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_hrv", user_id=USER, ts=ts,
                    source=Source.watch, modality=Modality.physio, type="hrv",
                    dimension=Dim.d2, claim=f"HRV(RMSSD) {rmssd} ms",
                    value={"rmssd": rmssd}, confidence=0.8,
                    consent_scope=ConsentScope.local_only, producer=Producer.device))
            stress = _num(row.get("stress"))
            if stress is not None:
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_stress", user_id=USER, ts=ts,
                    source=Source.watch, modality=Modality.physio, type="stress",
                    dimension=Dim.d2, claim=f"压力值 {int(stress)}",
                    value={"stress": stress}, confidence=0.75,
                    consent_scope=ConsentScope.local_only, producer=Producer.device))
            smin = _num(row.get("sleep_min"))
            if smin is not None:
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_sleep", user_id=USER, ts=ts,
                    source=Source.watch, modality=Modality.physio, type="sleep",
                    dimension=Dim.d3, claim=f"睡眠 {int(smin)} 分钟",
                    value={"sleep_min": smin,
                           "efficiency": _num(row.get("sleep_efficiency")),
                           "deep_min": _num(row.get("deep_min")),
                           "rem_min": _num(row.get("rem_min"))},
                    confidence=0.8, consent_scope=ConsentScope.local_only,
                    producer=Producer.device))
            steps = _num(row.get("steps"))
            if steps is not None:
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_act", user_id=USER, ts=ts,
                    source=Source.watch, modality=Modality.physio, type="activity",
                    dimension=Dim.d4, claim=f"步数 {int(steps)}，久坐 {row.get('sedentary_min')} 分",
                    value={"steps": steps, "sedentary_min": _num(row.get("sedentary_min"))},
                    confidence=0.7, consent_scope=ConsentScope.local_only,
                    producer=Producer.device))


def from_dialogue():
    path = HERE / "dialogue" / "dialogue_sample.jsonl"
    if not path.exists():
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            ts = d["ts"]
            sid = f"{_safe(ts)}_{d['dialogue_id']}"
            emo = d.get("gold_emotion")
            if emo:
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_emo", user_id=USER, ts=ts,
                    source=Source.app, modality=Modality.text, type="emotion_text",
                    dimension=Dim.d1, claim=d["user_text"], value=emo,
                    confidence=0.6, ref=d["dialogue_id"],
                    consent_scope=ConsentScope.full, producer=Producer.legacy))
            intent = d.get("gold_intent")
            if intent:
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_intent", user_id=USER, ts=ts,
                    source=Source.app, modality=Modality.text, type="intent",
                    dimension=Dim.d5, claim=f"意图 {intent}", value={"intent": intent},
                    confidence=0.6, ref=d["dialogue_id"],
                    consent_scope=ConsentScope.full, producer=Producer.legacy))


def main():
    from_watch()
    from_dialogue()
    out = HERE / "_generated_evidence.json"
    out.write_text(
        json.dumps([e.model_dump(mode="json") for e in evs], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    # 按维度统计
    by_dim = {}
    for e in evs:
        by_dim[e.dimension.value] = by_dim.get(e.dimension.value, 0) + 1
    print(f"生成 Evidence 共 {len(evs)} 条 -> {out}")
    print("按维度:", by_dim)


if __name__ == "__main__":
    main()
