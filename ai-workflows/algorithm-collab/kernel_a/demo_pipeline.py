# -*- coding: utf-8 -*-
"""
A 侧统筹主链路 Demo：多源信号 → Evidence → A 融合 StateSnapshot → B 契约 should_intervene。

严格遵守防“合不上”五条硬规则：
- 仅通过 shared.models.Evidence 和 shared.models.StateSnapshot 通信；
- B 侧时机闸门以契约回调函数签名 `should_intervene(snapshot: StateSnapshot, context: Dict) -> Dict`
  注入，当前内置符合冻结契约的 Mock B stub；待 B 侧实现完成后，一行替换 callback 即可零耦合真联调。

运行方式：
    python kernel_a/demo_pipeline.py --mode mock
    python kernel_a/demo_pipeline.py --mode samples
    python kernel_a/demo_pipeline.py --mode scenarios
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from shared.models import (  # noqa: E402
    ConsentScope,
    Dim,
    Evidence,
    Modality,
    Producer,
    RiskLevel,
    Source,
    StateSnapshot,
)

from kernel_a.fusion import FusionReport, fuse_with_report  # noqa: E402
from kernel_a.legacy_bridge import nine_dim_to_evidences, situation_to_evidences  # noqa: E402

ShouldInterveneFn = Callable[[StateSnapshot, Dict], Dict]


def mock_b_should_intervene(snapshot: StateSnapshot, context: Dict) -> Dict:
    """
    符合冻结契约 §4 签名的 B 侧时机闸门 Mock Stub（仅读 StateSnapshot + context）。
    B 侧同学完成真实 #6 时机闸门后，只需替换 run_end_to_end(..., intervene_fn=real_b_fn) 即可。
    """
    # 规则 1：契约五第 4 条 —— critical 优先于一切，立即熔断转介
    if snapshot.risk_level == RiskLevel.critical:
        return {
            "open": True,
            "level": "high",
            "action": "crisis_circuit_breaker",
            "reason": "risk_level=critical，禁止普通建议，立即触发安全熔断与求助通道",
        }

    # 规则 2：免打扰门控（warning 及以上除外）
    if context.get("dnd") and snapshot.risk_level == RiskLevel.normal:
        return {
            "open": False,
            "level": "low",
            "action": "defer_dnd",
            "reason": "用户处于免打扰状态且风险正常，暂缓主动干预",
        }

    # 规则 3：若存在多源冲突（核心维度 readiness=False 且 label=conflict_ask_only）→ 只发问不裁决
    conflict_dims = [
        d for d in ("d1", "d2", "d3", "d4", "d5", "d6")
        if getattr(snapshot, d) is not None and getattr(snapshot, d).label == "conflict_ask_only"
    ]
    if conflict_dims:
        return {
            "open": True,
            "level": "mid",
            "action": "ask_clarification_only",
            "reason": f"维度 {conflict_dims} 存在多源冲突，遵循只发问不裁决，仅发起温和澄清提问",
        }

    # 规则 4：高压 / 显著负向情绪 / warning 触发温和陪伴或呼吸动作卡
    if snapshot.risk_level == RiskLevel.warning:
        return {
            "open": True,
            "level": "high",
            "action": "gentle_safety_check",
            "reason": "risk_level=warning，优先提醒休息并确认身体状态",
        }

    d2_high = bool(snapshot.readiness and snapshot.readiness.get("d2") and snapshot.d2 and (snapshot.d2.value or 0) >= 0.68)
    d1_neg = bool(snapshot.readiness and snapshot.readiness.get("d1") and snapshot.d1 and (snapshot.d1.value or 0) <= -0.10)
    if d2_high or d1_neg:
        intent = snapshot.d5.label if (snapshot.d5 and snapshot.readiness and snapshot.readiness.get("d5")) else "listen"
        return {
            "open": True,
            "level": "mid",
            "action": f"support_{intent}",
            "reason": f"检测到压力/情绪负荷偏高，按当前意图({intent})开启轻柔支持",
        }

    return {
        "open": False,
        "level": "low",
        "action": "observe_quietly",
        "reason": "状态平稳或数据不足，保持安静陪伴不打扰",
    }


def run_end_to_end(
    user_id: str,
    ev_list: List[Evidence],
    *,
    window: str = "instant",
    context: Optional[Dict] = None,
    intervene_fn: ShouldInterveneFn = mock_b_should_intervene,
) -> Dict:
    """串联 Evidence → A 侧融合 StateSnapshot → B 侧契约决策，返回可序列化字典。"""
    report: FusionReport = fuse_with_report(user_id=user_id, ev_list=ev_list, window=window)
    decision = intervene_fn(report.snapshot, context or {"presence": True, "dnd": False})
    return {
        "snapshot": report.snapshot.model_dump(mode="json"),
        "conflict": {
            "status": report.conflict_report["status"],
            "policy": report.conflict_report["policy"],
            "note": report.conflict_report["note"],
            "suggested_questions": report.conflict_report["suggested_questions"],
        },
        "safety_reasons": report.safety_reasons,
        "schema_warnings": report.schema_warnings,
        "b_decision": decision,
    }


def _print_result(title: str, res: Dict) -> None:
    snap = res["snapshot"]
    print(f"\n==================== {title} ====================")
    print(f"快照 ID: {snap['snapshot_id']} | 时间: {snap['ts']} | 窗口: {snap['window']} | 风险: {snap['risk_level']}")
    for d in ("d1", "d2", "d3", "d4", "d5", "d6"):
        st = snap.get(d) or {}
        ready = (snap.get("readiness") or {}).get(d, False)
        print(
            f"  {d}: value={st.get('value')!s:<7} conf={st.get('confidence')!s:<6} "
            f"label={str(st.get('label')):<20} ready={ready} (ev={len(st.get('evidence_ids') or [])})"
        )
    print(f"冲突状态: {res['conflict']['status']} | 策略: {res['conflict']['policy']}")
    if res["conflict"]["suggested_questions"]:
        print(f"追问建议: {res['conflict']['suggested_questions'][0]}")
    if res["safety_reasons"]:
        print(f"安全告警: {res['safety_reasons']}")
    dec = res["b_decision"]
    print(f"B 侧契约决策: open={dec['open']} | level={dec['level']} | action={dec.get('action')} | reason={dec['reason']}")


def run_mock_demo() -> Dict:
    mock_path = _COLLAB_ROOT / "mock" / "evidence_sample.json"
    raw = json.loads(mock_path.read_text(encoding="utf-8"))
    evs = [Evidence.model_validate(x) for x in raw]
    res = run_end_to_end("u_1024", evs, window="instant")
    _print_result("Mode 1: mock/evidence_sample.json 全链路", res)
    return res


def _load_sample_evidences() -> List[Evidence]:
    """直接读取 samples/watch 与 samples/dialogue 转为标准 Evidence 列表（与 to_evidence.py 同口径）。"""
    samples_dir = _COLLAB_ROOT / "samples"
    evs: List[Evidence] = []
    user = "u_sample"

    def _safe(ts: str) -> str:
        return ts.replace(":", "").replace("+", "").replace("-", "")

    def _num(x):
        try:
            return float(x) if x not in (None, "", "NA", "null") else None
        except ValueError:
            return None

    watch_csv = samples_dir / "watch" / "watch_timeseries_sample.csv"
    if watch_csv.is_file():
        with open(watch_csv, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                ts = row["ts"]
                sid = _safe(ts)
                if (hr := _num(row.get("heart_rate"))) is not None:
                    evs.append(Evidence(
                        evidence_id=f"evt_{sid}_hr", user_id=user, ts=ts,
                        source=Source.watch, modality=Modality.physio, type="heart_rate",
                        dimension=Dim.d2, claim=f"心率 {int(hr)} bpm", value={"hr": hr},
                        confidence=0.85, consent_scope=ConsentScope.local_only, producer=Producer.device))
                if (rmssd := _num(row.get("rmssd"))) is not None:
                    evs.append(Evidence(
                        evidence_id=f"evt_{sid}_hrv", user_id=user, ts=ts,
                        source=Source.watch, modality=Modality.physio, type="hrv",
                        dimension=Dim.d2, claim=f"HRV {rmssd} ms", value={"rmssd": rmssd},
                        confidence=0.80, consent_scope=ConsentScope.local_only, producer=Producer.device))
                if (stress := _num(row.get("stress"))) is not None:
                    evs.append(Evidence(
                        evidence_id=f"evt_{sid}_stress", user_id=user, ts=ts,
                        source=Source.watch, modality=Modality.physio, type="stress",
                        dimension=Dim.d2, claim=f"压力值 {int(stress)}", value={"stress": stress},
                        confidence=0.75, consent_scope=ConsentScope.local_only, producer=Producer.device))
                if (smin := _num(row.get("sleep_min"))) is not None:
                    evs.append(Evidence(
                        evidence_id=f"evt_{sid}_sleep", user_id=user, ts=ts,
                        source=Source.watch, modality=Modality.physio, type="sleep",
                        dimension=Dim.d3, claim=f"睡眠 {int(smin)} 分钟",
                        value={"sleep_min": smin, "efficiency": _num(row.get("sleep_efficiency")),
                               "deep_min": _num(row.get("deep_min")), "rem_min": _num(row.get("rem_min"))},
                        confidence=0.80, consent_scope=ConsentScope.local_only, producer=Producer.device))
                if (steps := _num(row.get("steps"))) is not None:
                    evs.append(Evidence(
                        evidence_id=f"evt_{sid}_act", user_id=user, ts=ts,
                        source=Source.watch, modality=Modality.physio, type="activity",
                        dimension=Dim.d4, claim=f"步数 {int(steps)}，久坐 {row.get('sedentary_min')} 分",
                        value={"steps": steps, "sedentary_min": _num(row.get("sedentary_min"))},
                        confidence=0.70, consent_scope=ConsentScope.local_only, producer=Producer.device))

    dlg_jsonl = samples_dir / "dialogue" / "dialogue_sample.jsonl"
    if dlg_jsonl.is_file():
        for line in dlg_jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            ts = d["ts"]
            sid = f"{_safe(ts)}_{d['dialogue_id']}"
            if d.get("gold_emotion"):
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_emo", user_id=user, ts=ts,
                    source=Source.app, modality=Modality.text, type="emotion_text",
                    dimension=Dim.d1, claim=d["user_text"], value=d["gold_emotion"],
                    confidence=0.65, ref=d["dialogue_id"], producer=Producer.legacy))
            if d.get("gold_intent"):
                evs.append(Evidence(
                    evidence_id=f"evt_{sid}_intent", user_id=user, ts=ts,
                    source=Source.app, modality=Modality.text, type="intent",
                    dimension=Dim.d5, claim=f"意图 {d['gold_intent']}", value={"intent": d["gold_intent"]},
                    confidence=0.65, ref=d["dialogue_id"], producer=Producer.legacy))
    return evs


def run_samples_demo() -> List[Dict]:
    evs = _load_sample_evidences()
    checkpoints = [
        ("09:05 早间汇报紧张", "2026-12-14T09:05:00+08:00"),
        ("12:30 午后脑疲劳", "2026-12-14T12:30:00+08:00"),
        ("16:12 绘画后开心但有点飘", "2026-12-14T16:12:00+08:00"),
        ("23:00 晚间放松恢复", "2026-12-14T23:00:00+08:00"),
    ]
    results = []
    for title, cp_ts in checkpoints:
        sub = [e for e in evs if e.ts <= cp_ts]
        report = fuse_with_report("u_sample", sub, window="instant", now_ts=cp_ts)
        dec = mock_b_should_intervene(report.snapshot, {"presence": True, "dnd": False})
        res = {
            "snapshot": report.snapshot.model_dump(mode="json"),
            "conflict": {
                "status": report.conflict_report["status"],
                "policy": report.conflict_report["policy"],
                "note": report.conflict_report["note"],
                "suggested_questions": report.conflict_report["suggested_questions"],
            },
            "safety_reasons": report.safety_reasons,
            "schema_warnings": report.schema_warnings,
            "b_decision": dec,
        }
        _print_result(f"Samples 时间轴 · {title}", res)
        results.append(res)
    return results


def run_scenarios_demo() -> List[Dict]:
    results = []

    # 场景 A：身心冲突（只发问不裁决）
    conflict_evs = [
        Evidence(
            evidence_id="demo_cf_text", user_id="u_demo", ts="2026-12-16T10:00:00+08:00",
            source=Source.app, modality=Modality.text, type="emotion_text", dimension=Dim.d1,
            claim="我没事，挺好的，不用管我", value={"valence": 0.25, "arousal": 0.30, "label": "calm"},
            confidence=0.78, ref="msg://demo_cf", producer=Producer.legacy,
        ),
        Evidence(
            evidence_id="demo_cf_hr", user_id="u_demo", ts="2026-12-16T09:59:30+08:00",
            source=Source.watch, modality=Modality.physio, type="heart_rate", dimension=Dim.d2,
            claim="实时心率 116 bpm，HRV 21 ms，压力 82", value={"hr": 116, "rmssd": 21, "stress": 82},
            confidence=0.88, ref="watch://demo_cf", producer=Producer.device,
        ),
    ]
    r1 = run_end_to_end("u_demo", conflict_evs)
    _print_result("答辩场景 1：文本“我没事” vs 心率飙升（只发问不裁决）", r1)
    results.append(r1)

    # 场景 B：安全红旗 critical 最高优先熔断
    crisis_evs = [
        Evidence(
            evidence_id="demo_rf_1", user_id="u_demo", ts="2026-12-16T22:10:00+08:00",
            source=Source.app, modality=Modality.text, type="red_flag", dimension=Dim.safety,
            claim="检测到自伤意图红旗", value={"risk_level": "critical", "category": "suicide_self_harm"},
            confidence=0.95, ref="msg://demo_rf", producer=Producer.B,
        ),
    ]
    r2 = run_end_to_end("u_demo", crisis_evs, context={"presence": True, "dnd": True})
    _print_result("答辩场景 2：critical 安全红旗（穿透免打扰立即熔断）", r2)
    results.append(r2)

    # 场景 C：原九维 Empathy v15 内核桥接 → 六维快照
    legacy_9d = {
        "depressed_mood": {"status": "measured", "severity": "moderate", "support_role": "current", "evidence_ids": ["E1"]},
        "sleep_disorder": {"status": "measured", "severity": "severe", "support_role": "current", "evidence_ids": ["E2"]},
        "fatigue": {"status": "measured", "severity": "moderate", "support_role": "current", "evidence_ids": ["E3"]},
        "suicidal_ideation": {"status": "measured", "kind": "fear_of_death", "severity": "mild", "evidence_ids": ["E4"]},
        "appetite_change": {"status": "no_evidence"},
    }
    catalog = {"E1": "这几天心情一直压着", "E2": "连续三天凌晨三点才睡着", "E3": "白天浑身发沉", "E4": "我挺怕自己熬出大病的"}
    legacy_sit = {"emotion": "焦虑低落", "need": "being_understood", "topic": "熬夜赶工", "constraints": ["晚上不想喝茶"]}
    bridged_evs = (
        nine_dim_to_evidences("u_demo", "2026-12-16T23:00:00+08:00", legacy_9d, evidence_catalog=catalog)
        + situation_to_evidences("u_demo", "2026-12-16T23:00:00+08:00", legacy_sit)
    )
    r3 = run_end_to_end("u_demo", bridged_evs)
    _print_result("答辩场景 3：原九维 Empathy v15 内核桥接（含“怕死”非危机边界）", r3)
    results.append(r3)

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="白泽算法协作 A 侧主链路 Demo")
    parser.add_argument("--mode", choices=["mock", "samples", "scenarios", "all"], default="all")
    args = parser.parse_args()
    if args.mode in ("mock", "all"):
        run_mock_demo()
    if args.mode in ("samples", "all"):
        run_samples_demo()
    if args.mode in ("scenarios", "all"):
        run_scenarios_demo()


if __name__ == "__main__":
    main()
