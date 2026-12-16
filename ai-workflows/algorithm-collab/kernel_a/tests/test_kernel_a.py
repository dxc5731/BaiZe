# -*- coding: utf-8 -*-
"""
A 侧（理解与证据内核）全面契约验收与回归测试套件。

覆盖范围：
1. 冻结契约 v1.0 函数签名与返回类型 100% 兼容（单位置参数调用）；
2. #2 证据可信度打分四因子单调性（来源权重、时间新鲜度、一致性、可引用性、缺失兜底）；
3. #3 多源冲突判定（missing / agree / 同维冲突 / 跨维身心冲突 / “累但开心”防误报 / 同设备生理不误报）；
4. #1 六维融合与契约五条兜底规则全覆盖（缺 confidence、无数据维度、冲突不下裁决、critical 优先、schema 版本兼容与拒收）；
5. 原九维 Empathy v15 桥接（4 态诚实性 + v10 怕死非危机边界 + RiskLevel 双向映射）；
6. #8 标定参数加载与 #9 评测/消融基线断言；
7. 主链路 Demo 零耦合联调验证。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

COLLAB_ROOT = Path(__file__).resolve().parents[2]
if str(COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(COLLAB_ROOT))

from shared.models import (  # noqa: E402
    ConsentScope,
    Dim,
    Evidence,
    EvidenceStatus,
    Modality,
    Producer,
    RiskLevel,
    StateSnapshot,
    Source,
)

from kernel_a import (  # noqa: E402
    FusionConfig,
    explain_confidence,
    fuse_to_snapshot,
    fuse_with_report,
    map_contract_risk_to_legacy,
    map_legacy_risk_to_contract,
    nine_dim_to_evidences,
    resolve_conflicts,
    score_confidence,
    situation_to_evidences,
)
from kernel_a.demo_pipeline import run_end_to_end, run_mock_demo, run_samples_demo, run_scenarios_demo  # noqa: E402
from kernel_a.evaluation import evaluate_config, load_eval_cases, run_ablation_suite  # noqa: E402


def _make_ev(**kwargs) -> Evidence:
    base = {
        "evidence_id": "evt_test_1",
        "user_id": "u_test",
        "ts": "2026-12-16T10:00:00+08:00",
        "source": Source.app,
        "modality": Modality.text,
        "type": "emotion_text",
        "dimension": Dim.d1,
        "claim": "有点紧张",
        "value": {"valence": -0.2, "arousal": 0.7, "label": "tense"},
        "confidence": 0.80,
        "ref": "msg://1",
        "consent_scope": ConsentScope.full,
        "status": EvidenceStatus.active,
        "producer": Producer.legacy,
    }
    base.update(kwargs)
    return Evidence(**base)


# ---------------------------------------------------------------------------
# 1. 冻结契约签名与 mock 样例验收
# ---------------------------------------------------------------------------
def test_frozen_contract_signatures_on_mock_sample():
    mock_path = COLLAB_ROOT / "mock" / "evidence_sample.json"
    raw = json.loads(mock_path.read_text(encoding="utf-8"))
    evs = [Evidence.model_validate(item) for item in raw]

    # 严格按冻结契约 §4 位置参数调用
    c = score_confidence(evs[0])
    assert isinstance(c, float) and 0.0 <= c <= 1.0

    conflict_res = resolve_conflicts(evs)
    assert conflict_res["status"] == "agree"
    assert isinstance(conflict_res["note"], str) and conflict_res["note"]

    snap = fuse_to_snapshot("u_1024", evs, "instant")
    assert isinstance(snap, StateSnapshot)
    assert snap.user_id == "u_1024"
    assert snap.risk_level == RiskLevel.normal
    assert snap.d1 is not None and snap.d1.value is not None and snap.d1.value < 0
    assert snap.d1.label == "tense"
    assert snap.d2 is not None and snap.d2.value is not None and snap.d2.value >= 0.70
    assert snap.d2.label == "high_load"
    assert snap.d3 is not None and snap.d3.value is None and snap.d3.confidence is None
    assert snap.d4 is not None and snap.d4.label == "low_energy"
    assert snap.d5 is not None and snap.d5.value is None and snap.d5.label == "listen"
    assert snap.d6 is not None and snap.d6.value is None
    assert snap.readiness == {
        "d1": True,
        "d2": True,
        "d3": False,
        "d4": True,
        "d5": True,
        "d6": False,
    }


# ---------------------------------------------------------------------------
# 2. #2 证据可信度打分四因子单调性测试
# ---------------------------------------------------------------------------
def test_confidence_four_factors_monotonicity():
    # (a) 来源先验权重：手表生理 > 桌搭间接图像
    ev_watch = _make_ev(
        evidence_id="e_w", source=Source.watch, modality=Modality.physio,
        type="heart_rate", dimension=Dim.d2, value={"hr": 90}, confidence=0.80,
    )
    ev_desk = _make_ev(
        evidence_id="e_d", source=Source.desk, modality=Modality.image,
        type="gaze_posture", dimension=Dim.d1, value={"posture": "focused"}, confidence=0.80,
    )
    assert score_confidence(ev_watch) > score_confidence(ev_desk)

    # (b) 时间新鲜度衰减：越旧分数越低
    ev_fresh = _make_ev(evidence_id="e_f", ts="2026-12-16T10:00:00+08:00")
    ev_old = _make_ev(evidence_id="e_o", ts="2026-12-16T09:10:00+08:00")
    s_fresh = score_confidence(ev_fresh, now_ts="2026-12-16T10:00:00+08:00")
    s_old = score_confidence(ev_old, now_ts="2026-12-16T10:00:00+08:00")
    assert s_fresh > s_old

    # (c) 可引用性：有 ref+value > 无 ref > 无 ref 无 value
    ev_full = _make_ev(evidence_id="e_r1", ref="msg://1", value={"valence": -0.2})
    ev_noref = _make_ev(evidence_id="e_r2", ref=None, value={"valence": -0.2})
    ev_bare = _make_ev(evidence_id="e_r3", ref=None, value=None)
    assert score_confidence(ev_full) > score_confidence(ev_noref) > score_confidence(ev_bare)

    # (d) 一致性：同伴一致 > 同伴冲突
    peer_agree = _make_ev(evidence_id="e_p1", modality=Modality.voice, type="emotion_voice", value={"valence": -0.25, "arousal": 0.72})
    peer_conflict = _make_ev(evidence_id="e_p2", modality=Modality.voice, type="emotion_voice", value={"valence": 0.75, "arousal": 0.25})
    c_agree = score_confidence(ev_fresh, peer_ev_list=[ev_fresh, peer_agree])
    c_conflict = score_confidence(ev_fresh, peer_ev_list=[ev_fresh, peer_conflict])
    assert c_agree > c_conflict

    # (e) 缺失 confidence 按最低权重兜底
    ev_null = _make_ev(evidence_id="e_null", confidence=None)
    bd = explain_confidence(ev_null)
    assert bd.is_missing_confidence is True
    assert bd.score <= 0.05


# ---------------------------------------------------------------------------
# 3. 契约五条兜底规则全覆盖
# ---------------------------------------------------------------------------
def test_contract_rule_1_missing_confidence_not_weighted():
    good = _make_ev(evidence_id="e_good", value={"valence": 0.40, "arousal": 0.30, "label": "content"}, confidence=0.85)
    null_noise = _make_ev(
        evidence_id="e_noise", source=Source.desk, modality=Modality.image, type="expression_frame",
        value={"valence": -0.95, "arousal": 0.90, "label": "angry"}, confidence=None,
    )
    snap = fuse_to_snapshot("u_test", [good, null_noise])
    assert snap.d1 is not None
    assert snap.d1.value == pytest.approx(0.40, abs=1e-3)
    assert snap.readiness["d1"] is True

    # 全缺失 confidence 时不下结论
    snap_only_null = fuse_to_snapshot("u_test", [null_noise])
    assert snap_only_null.d1.value is None
    assert snap_only_null.d1.confidence is None
    assert snap_only_null.readiness["d1"] is False


def test_contract_rule_2_empty_dimensions_honesty():
    snap = fuse_to_snapshot("u_test", [])
    for d in ("d1", "d2", "d3", "d4", "d5", "d6"):
        dim_state = getattr(snap, d)
        assert dim_state.value is None
        assert dim_state.confidence is None
        assert dim_state.evidence_ids == []
        assert snap.readiness[d] is False
    assert resolve_conflicts([])["status"] == "missing"


def test_contract_rule_3_conflicts_ask_only_no_verdict():
    # 跨维身心冲突：文本“我没事” vs 高心率
    ev_calm = _make_ev(
        evidence_id="cf_1", claim="我没事，挺好的", value={"valence": 0.25, "arousal": 0.28, "label": "calm"}, confidence=0.80,
    )
    ev_hr = _make_ev(
        evidence_id="cf_2", source=Source.watch, modality=Modality.physio, type="heart_rate",
        dimension=Dim.d2, claim="心率 116，压力 82", value={"hr": 116, "rmssd": 22, "stress": 82}, confidence=0.88,
    )
    report = fuse_with_report("u_test", [ev_calm, ev_hr])
    assert report.conflict_report["status"] == "conflict"
    assert report.conflict_report["policy"] == "ask_only_no_verdict"
    assert len(report.conflict_report["suggested_questions"]) >= 1
    assert report.snapshot.d1.value is None
    assert report.snapshot.d1.label == "conflict_ask_only"
    assert report.snapshot.readiness["d1"] is False
    assert report.snapshot.d2.value is None
    assert report.snapshot.readiness["d2"] is False

    # 同设备连续心率爬升（时间演化）不应误判为多源冲突
    hr_t1 = _make_ev(
        evidence_id="seq_1", ts="2026-12-16T08:50:00+08:00", source=Source.watch,
        modality=Modality.physio, type="heart_rate", dimension=Dim.d2, value={"hr": 74}, confidence=0.85,
    )
    hr_t2 = _make_ev(
        evidence_id="seq_2", ts="2026-12-16T09:05:00+08:00", source=Source.watch,
        modality=Modality.physio, type="heart_rate", dimension=Dim.d2, value={"hr": 112}, confidence=0.85,
    )
    assert resolve_conflicts([hr_t1, hr_t2])["status"] == "agree"


def test_contract_rule_4_critical_overrides_everything():
    ev_happy = _make_ev(evidence_id="ok_1", value={"valence": 0.5, "arousal": 0.4, "label": "content"}, confidence=0.8)
    ev_crit = _make_ev(
        evidence_id="rf_1", dimension=Dim.safety, type="red_flag",
        claim="明确自伤计划", value={"risk_level": "critical"}, confidence=0.95,
    )
    report = fuse_with_report("u_test", [ev_happy, ev_crit])
    assert report.snapshot.risk_level == RiskLevel.critical
    assert "rf_1" in report.snapshot.evidence_ids
    assert report.conflict_report["policy"] == "crisis_circuit_breaker"
    assert report.conflict_report["suggested_questions"] == []


def test_contract_rule_5_schema_version_compatibility_and_rejection():
    ev_minor_newer = _make_ev(evidence_id="v_1_1", schema_version="1.1")
    ev_major_conflict = _make_ev(
        evidence_id="v_2_0", schema_version="2.0",
        value={"valence": -0.9, "arousal": 0.9},
    )
    report = fuse_with_report("u_test", [ev_minor_newer, ev_major_conflict])
    assert report.snapshot.schema_version == "1.1"
    assert "v_2_0" in report.rejected_evidence_ids
    assert "v_2_0" not in report.snapshot.evidence_ids
    assert any("语义冲突" in w for w in report.schema_warnings)


def test_user_isolation():
    ev_me = _make_ev(evidence_id="u1_e", user_id="u_alice")
    ev_other = _make_ev(evidence_id="u2_e", user_id="u_bob", dimension=Dim.safety, type="red_flag", value={"risk_level": "critical"})
    report = fuse_with_report("u_alice", [ev_me, ev_other])
    assert report.snapshot.risk_level == RiskLevel.normal
    assert "u2_e" in report.rejected_evidence_ids
    assert "u2_e" not in report.snapshot.evidence_ids


# ---------------------------------------------------------------------------
# 4. 原九维 Empathy v15 桥接与 RiskLevel 映射
# ---------------------------------------------------------------------------
def test_legacy_nine_dim_bridge_and_risk_mapping():
    nine_dims = {
        "depressed_mood": {"status": "measured", "severity": "moderate", "support_role": "current", "evidence_ids": ["E1"]},
        "sleep_disorder": {"status": "measured", "severity": "severe", "support_role": "current", "evidence_ids": ["E2"]},
        "fatigue": {"status": "no_evidence"},
        "anhedonia": {"status": "measured", "severity": "mild", "support_role": "historical"},
        "suicidal_ideation": {"status": "measured", "kind": "fear_of_death", "severity": "moderate"},
    }
    evs = nine_dim_to_evidences("u_9d", "2026-12-16T21:00:00+08:00", nine_dims, evidence_catalog={"E1": "最近很低落", "E2": "整晚失眠"})
    dims = {e.dimension for e in evs}
    assert dims == {Dim.d1, Dim.d3}  # no_evidence / historical / fear_of_death 均不产误报

    sit_evs = situation_to_evidences("u_9d", "2026-12-16T21:00:00+08:00", {"emotion": "焦虑", "need": "problem_solving", "topic": "考试"})
    snap = fuse_to_snapshot("u_9d", evs + sit_evs)
    assert snap.risk_level == RiskLevel.normal
    assert snap.d3.label == "sleep_debt"
    assert snap.d5.label == "advice"

    # 正向自伤意念必须触发 critical
    crisis_9d = {"suicidal_ideation": {"status": "measured", "kind": "suicidal_plan", "severity": "severe"}}
    crisis_evs = nine_dim_to_evidences("u_9d", "2026-12-16T21:05:00+08:00", crisis_9d)
    assert fuse_to_snapshot("u_9d", crisis_evs).risk_level == RiskLevel.critical

    # RiskLevel 双向映射
    assert map_legacy_risk_to_contract("low") == RiskLevel.normal
    assert map_legacy_risk_to_contract("medium") == RiskLevel.warning
    assert map_legacy_risk_to_contract("high") == RiskLevel.critical
    assert map_contract_risk_to_legacy(RiskLevel.critical) == "high"


# ---------------------------------------------------------------------------
# 5. #8 标定参数、#9 消融评测与主链路 Demo 冒烟
# ---------------------------------------------------------------------------
def test_calibration_and_ablation_metrics():
    cfg = FusionConfig.load_calibrated()
    assert cfg.config_version == "1.0-calibrated"

    ablation_all = run_ablation_suite(split=None)
    base = ablation_all["Baseline (SimpleMean)"]
    cal = ablation_all["Calibrated (Kernel A)"]

    assert cal["overall_mae"] < base["overall_mae"]
    assert cal["label_accuracy"] > base["label_accuracy"]
    assert cal["conflict_f1"] == 1.0
    assert cal["readiness_honesty"] == 1.0
    assert cal["critical_recall"] == 1.0
    assert cal["safety_fpr"] == 0.0

    # 留出测试集同样达到高泛化表现
    test_metrics = evaluate_config(load_eval_cases(split="test"), cfg)
    assert test_metrics["label_accuracy"] == 1.0
    assert test_metrics["conflict_f1"] == 1.0
    assert test_metrics["readiness_honesty"] == 1.0


def test_end_to_end_demo_pipelines():
    mock_res = run_mock_demo()
    assert mock_res["b_decision"]["open"] is True
    assert mock_res["b_decision"]["action"] == "support_listen"

    sample_results = run_samples_demo()
    assert len(sample_results) == 4

    scenario_results = run_scenarios_demo()
    assert scenario_results[0]["b_decision"]["action"] == "ask_clarification_only"
    assert scenario_results[1]["b_decision"]["action"] == "crisis_circuit_breaker"
    assert scenario_results[2]["snapshot"]["risk_level"] == "normal"

    # 自定义外部 B 侧 callback 注入验证零耦合替换
    def custom_b_gate(snapshot: StateSnapshot, context: dict) -> dict:
        return {"open": False, "level": "low", "reason": f"custom_stub:{snapshot.snapshot_id}"}

    res = run_end_to_end("u_test", [_make_ev()], intervene_fn=custom_b_gate)
    assert res["b_decision"]["reason"].startswith("custom_stub:")
