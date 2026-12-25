from collections import Counter
from datetime import datetime, time, timedelta
from types import SimpleNamespace

import pytest
from app.workflows.algorithm_path import workflows_root
from app.workflows.knowledge_loader import get_valid_action_codes, load_action_cards
from app.workflows.state_snapshot_bridge import is_physio_critical_event
from health_kernel.anomaly_gate import AnomalyGate, score_minute
from health_kernel.baseline import compute_baseline
from health_kernel.quality import MINUTE, Minute
from intervention_kernel.habit_matcher import (
    Preparation,
    parse_habit,
    retrieve_competence_evidences,
)
from intervention_kernel.outcome import InterventionOutcome
from intervention_kernel.pipeline import evaluate_window
from intervention_kernel.timing_gate import suppression_reason
from pydantic import ValidationError
from shared.health_models import LOCAL, ActivityState, MetricType
from shared.intervention_models import (
    Esp32SmallScreenPopupPayload,
    PopupButtonSpec,
    TextBreathingGuideSpec,
)
from shared.models import Evidence

AT = datetime(2026, 12, 14, 8, 50, tzinfo=LOCAL)


def test_watch_action_registration():
    cards = {card["code"]: card for card in load_action_cards(include_watch=True)}
    assert cards["AC-BREATHE-60S"]["duration"] == "60 秒"
    assert "AC-BREATHE-60S" not in get_valid_action_codes()
    assert "AC-BREATHE-478" in get_valid_action_codes()


def test_lookup_override_and_container_mount(monkeypatch, tmp_path):
    root = tmp_path / "app" / "ai-workflows"
    (root / "algorithm-collab").mkdir(parents=True)
    origin = tmp_path / "app" / "app" / "workflows" / "bridge.py"
    monkeypatch.delenv("BAIZE_ALGO_ROOT", raising=False)
    assert workflows_root(str(origin)) == root
    other = tmp_path / "other" / "ai-workflows"
    (other / "algorithm-collab").mkdir(parents=True)
    for path in (other, other.parent, other / "algorithm-collab"):
        monkeypatch.setenv("BAIZE_ALGO_ROOT", str(path))
        assert workflows_root(str(origin)) == other


def window(hr=114, spo2=98, context=(), **kwargs):
    base, hrv = [
        compute_baseline([], user_id="u", is_demo=False, metric_type=m, at=AT).model_copy(
            update={
                "median_val": 65 if m == MetricType.heart_rate else 45,
                "mad_val": 4 if m == MetricType.heart_rate else 8,
                "sample_days": 7,
                "is_cold_start": False,
            }
        )
        for m in (MetricType.heart_rate, MetricType.rmssd)
    ]
    gate = AnomalyGate()
    for i in range(5):
        point = Minute(AT + (i - 5) * MINUTE, "u", False, hr, 19, spo2)
        result = gate.evaluate(score_minute(point, base, hrv))
        if i == 0:
            assert result.reason != "critical"
    return evaluate_window(gate, result, base, slots=[], preparations=[], context=context, **kwargs)


@pytest.mark.parametrize("hr,spo2", [(150, 99), (40, 97), (70, 89)])
def test_extreme_critical_before_dnd_and_structured_bridge(hr, spo2):
    evaluation = window(hr, spo2, dnd=(time(8), time(9)))
    assert evaluation.decision.route == "critical_safety_alert"
    assert evaluation.snapshot.risk_level == "critical"
    assert not evaluation.decision.action_card_code
    ev = evaluation.evidence[0]
    assert ev.modality == "physio" and "physio_d2" not in ev.evidence_id
    report = SimpleNamespace(snapshot=evaluation.snapshot, critical_evidence_ids=[ev.evidence_id])
    assert is_physio_critical_event(report, [ev])
    legacy = SimpleNamespace(snapshot=evaluation.snapshot, safety_reasons=["[wf1_1_physio_d2]"])
    assert is_physio_critical_event(legacy, [])


def test_routing_conflict_and_gentle():
    calm = Evidence(
        evidence_id="me",
        user_id="u",
        ts=AT.isoformat(),
        source="app",
        modality="text",
        type="emotion_text",
        dimension="d1",
        claim="我没事，挺好的",
        value={"valence": 0.2, "arousal": 0.3, "label": "calm"},
        confidence=0.9,
    )
    decision = window(context=[calm]).decision
    assert decision.route == "ask_clarification_only"
    assert decision.popup_payload.title == "状态轻核实"
    assert [b.label for b in decision.popup_payload.buttons] == ["刚在活动", "有点紧绷"]
    assert (
        window(context=[calm.model_copy(update={"is_demo": True})]).decision.route
        == "gentle_stress_popup"
    )
    assert suppression_reason(AT, ActivityState.rest, False, 0.7, None) == "positive_flow"
    assert suppression_reason(AT, ActivityState.rest, True, 0, None) == "exercise_habit"
    assert InterventionOutcome(pre_hr_bpm=75, post_hr_bpm=81, feedback="unwell").hr_delta_bpm == -6


def test_habits_and_preparation_provenance():
    meeting = parse_habit("m", "每周一9:00组会")
    assert meeting.matches(AT - 10 * MINUTE) and meeting.matches(AT + 40 * MINUTE)
    assert not meeting.matches(AT - 11 * MINUTE) and not meeting.matches(AT + 41 * MINUTE)
    jog = parse_habit("j", "周二四六晚上七点跑步")
    assert jog.weekdays == {1, 3, 5} and jog.start == time(19)
    records = [
        Preparation(evidence_id=str(i), ts=AT + timedelta(days=offset), text=text, source="goal")
        for i, (offset, text) in enumerate(
            [
                (-1, "没读完论文"),
                (-8, "读完论文"),
                (1, "读完论文"),
                (-1, "完成了跑步"),
                (-2, "完成了组会汇报"),
            ]
        )
    ]
    assert retrieve_competence_evidences("组会", AT, records) == [("4", "完成了组会汇报")]


@pytest.mark.parametrize(
    "field,limit",
    [("title", 8), ("primary_text", 40), ("scroll_detail_text", 60), ("top_status_line", 24)],
)
def test_screen_limits(field, limit):
    data = window().decision.popup_payload.model_dump()
    for invalid in ("好" * (limit + 1), "好🙂", "字❤️", "字\n"):
        with pytest.raises(ValidationError):
            Esp32SmallScreenPopupPayload.model_validate({**data, field: invalid})
    with pytest.raises(ValidationError):
        PopupButtonSpec(button_id="b", role="primary", label="好🙂", action="ok")
    with pytest.raises(ValidationError):
        TextBreathingGuideSpec(phase_texts=["呼", "吸", "停🙂"])


def test_replay_is_deterministic(run):
    from health_kernel.scenarios.linche_14d import replay

    assert replay(seed=42) == run
    for scene in run.scenes.values():
        assert (
            scene.evaluation.snapshot.produced_at
            == scene.evaluation.decision.evaluated_at.isoformat()
        )


def test_four_scenes(run):
    counts = Counter(s.local_date for s in run.segments)
    assert len(counts) == 14 and all(6 <= n <= 12 for n in counts.values())
    assert sum(s.sample_count for s in run.segments) == run.minutes == 14 * 1440
    assert all(s.is_demo for s in run.segments)
    sat = run.scenes["sat_1915_jogging"]
    mon = run.scenes["mon_0850_meeting"]
    wed = run.scenes["wed_1530_milktea"]
    fri = run.scenes["fri_0145_gaming"]
    assert sat.hr == 128 and sat.evaluation.decision.route == "suppress_habit_or_flow"
    assert (
        sat.evaluation.decision.matched_memory_ids == ["m-run"]
        and not sat.evaluation.decision.should_popup
    )
    assert mon.hr == 114 and mon.outcome.hr_delta_bpm == 32
    assert mon.baseline_hr == pytest.approx(66, abs=1) and mon.baseline_rmssd == pytest.approx(
        46, abs=1
    )
    decision = mon.evaluation.decision
    payload = decision.popup_payload
    assert (
        decision.route == "empathy_empower_popup" and decision.action_card_code == "AC-BREATHE-60S"
    )
    assert set(decision.competence_evidence_ids) == {"star-papers", "note-ppt"}
    assert payload.top_status_line == "HR 114 | HRV 19ms" and payload.fullscreen
    assert (
        "4篇论文" not in payload.primary_text
        and "师兄" not in payload.primary_text
        and payload.title == "会前先稳一下"
        and len(payload.primary_text) <= 40
    )
    assert "[演示数据]" in payload.scroll_detail_text and payload.breathing_guide.duration_sec == 60
    assert mon.body.measurement_count_14d == 3 and wed.body.measurement_count_14d == 4
    assert wed.evaluation.decision.route == "observe_quietly" and wed.body.delta_14d_kg == 1.8
    assert wed.body.trend == "rising" and "控糖" in wed.goal
    assert fri.hr == 108 and fri.evaluation.snapshot.d2.label == "high_load"
    assert fri.evaluation.decision.suppression_reason == "sleep_dnd"
    assert fri.sleep.avg_sleep_3d_min == 288 and fri.sleep.rolling_debt_min > 400
