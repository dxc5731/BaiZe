"""Calibration artifacts below are synthetic and confined to isolated test databases."""

import json
from datetime import timedelta

import numpy as np
import pytest
from app.core.config import settings

from .test_dual_link_e2e import API, lab, safety_lab  # noqa: F401


def calibration():
    def pattern(names, hits, cov):
        return {
            "features": names,
            "covariance": cov,
            "validation": {"hits": hits, "trials": 100},
        }

    a = pattern(
        ["pulse", "variability", "phone"], 94, [[4, 1, 0], [1, 9, 0], [0, 0, 16]]
    )
    a["forecast_validation"] = [
        {"feature": "variability", "until_s": t, "hits": n, "trials": 100}
        for t, n in [(20, 87), (30, 78)]
    ]
    return {
        "schema_version": 1,
        "algorithm_version": "baize-fusion-1",
        "validation_dataset": "synthetic-100",
        "calibration_id": "fixture",
        "target": "current_resting_load",
        "device_ids": ["watch", "phone"],
        "activity": "rest",
        "unit": "fixture_units",
        "window_s": 300,
        "delta_task": 4.0,
        "conflict_cutoff": 3.0,
        "features": {
            "pulse": {
                "chain": "watch",
                "metric": "hr",
                "slope": 1.0,
                "intercept": 0.0,
                "bias": 2.0,
                "fresh_s": 60,
            },
            "variability": {
                "chain": "watch",
                "metric": "rmssd",
                "slope": 2.0,
                "intercept": 0.0,
                "bias": 2.0,
                "fresh_s": 5,
                "forecast": {"p0": 0.4, "q": 0.2, "horizon_s": 30},
            },
            "phone": {
                "chain": "context",
                "metric": "hr",
                "slope": 1.0,
                "intercept": 0.0,
                "bias": 1.0,
                "fresh_s": 60,
            },
        },
        "patterns": [
            a,
            pattern(["pulse", "phone"], 80, [[4, 1], [1, 16]]),
            pattern(["pulse"], 68, [[4]]),
        ],
    }


@pytest.fixture
def calibrated(lab, safety_lab, monkeypatch, tmp_path):  # noqa: F811
    client, headers, _, sql = lab
    post, sample, poll, clock, _ = safety_lab
    index = 0

    def install(model):
        nonlocal index
        index += 1
        path = tmp_path / f"cal-{index}.json"
        path.write_text(json.dumps(model), encoding="utf-8")
        monkeypatch.setattr(settings, "health_calibration_path", str(path))

    install(calibration())
    clock[0] = clock[0].replace(hour=13, minute=10)
    anchor = clock[0]
    days = [i for i in range(1, 20) if (anchor - timedelta(days=i)).weekday() < 5][:7]
    for i, days_ago in enumerate(days):
        post(sample(-86400 * days_ago, f"ref-{i}", hr=65 + i))
    post(*(sample(-60 * i, f"hr-{i}", hr=72, worn=True) for i in range(5)))

    def send(rows=(), **kw):
        res = client.post(
            API + "/wearables/stream-window",
            headers=headers,
            json={"samples": rows, **kw},
        )
        assert res.status_code == 200, res.text
        return res.json()["data"]

    def read():
        return client.get(API + "/wearables/assessment", headers=headers).json()["data"]

    def phone(value=73, source="independent", **kwargs):
        res = send(
            [sample(0, source, hr=value, worn=True, **kwargs)], device_id="phone"
        )
        return [f["id"] for f in res["facts"] if f["source_event_id"] == source]

    return send, read, phone, sample, poll, clock, sql, install


def test_e01_e03_e06_calibrated_levels_and_wilson(calibrated):
    send, read, phone, sample, *_ = calibrated
    c = read()
    b = send(context_refs=phone())
    a = send([sample(0, "hrv", rmssd=36, worn=True)])
    for result, level, pct, ci in [
        (a, 0, 94, [87.52, 97.22]),
        (b, 1, 80, [71.12, 86.66]),
        (c, 2, 68, [58.34, 76.33]),
    ]:
        assert result["degradation_level"] == level and result["confidence_pct"] == pct
        assert result["confidence_interval_pct"] == pytest.approx(ci, abs=0.03)
        assert (
            result["delta_task"] == 4
            and result["assessment"]["unit"] == "fixture_units"
        )
    cov = np.array([[4, 1, 0], [1, 9, 0], [0, 0, 16]])
    expected = np.linalg.solve(cov, [1, 1, 1])
    expected /= expected.sum()
    assert list(a["assessment"]["weights"].values()) == pytest.approx(expected)
    assert a["assessment"]["estimate"] == pytest.approx(expected @ [70, 70, 72])
    assert a["assessment"]["variance"] == pytest.approx(expected @ cov @ expected)


def test_simplex_inverse_variance_and_active_boundary():
    from health_kernel.target_fusion import minimum_variance_simplex

    assert minimum_variance_simplex(np.diag([4.0, 16.0]))[0] == pytest.approx(
        [0.8, 0.2]
    )
    w, var = minimum_variance_simplex(np.array([[1.0, 2.0], [2.0, 5.0]]))
    assert list(w) == [1.0, 0.0] and var == 1


def test_e20_copy_and_rejected_or_stale_channel(calibrated):
    send, read, phone, sample, _, clock, *_ = calibrated
    initial = read()
    root = next(f["id"] for f in initial["facts"] if f["source_event_id"] == "hr-0")
    for refs in ([root, root], phone(source="hr-0")):
        copy = send(context_refs=refs)
        assert (
            copy["confidence_pct"] == 68
            and copy["degradation_level"] == 2
            and len(copy["fusion_evidence"]) == 1
        )
    clock[0] += timedelta(seconds=1)
    assert (
        send(context_refs=phone(value=110, source="independent"))["conflict_status"]
        == "conflict_unresolved"
    )
    clock[0] += timedelta(seconds=1)
    phone(value=115, source="dirty", signal_quality=0.1)
    assert read()["confidence_pct"] == 68
    clock[0] += timedelta(seconds=61)
    data = send([sample(0, "new", hr=72, worn=True)])
    assert data["confidence_pct"] == 68 and data["conflict_status"] == "none"


def test_e19_statistical_conflict_and_separate_dimensions(calibrated):
    send, _, phone, sample, poll, *_ = calibrated
    r = send([sample(0, "extreme", spo2=87, worn=True)], context_refs=phone(97))
    assert r["standardized_difference"] == pytest.approx(26 / np.sqrt(18))
    assert (
        r["conflict_status"] == "conflict_unresolved"
        and r["assessment"] is r["confidence_pct"] is None
    )
    assert len(r["fusion_evidence"]) == 2 and all(
        e["measured_at"] for e in r["fusion_evidence"]
    )
    assert r["safety_action"]["action"] == "remeasure_now" and poll()
    subjective = send(
        [sample(0, "run", hr=120, activity_state="exercise")],
        device_id="other",
        reported_state="感觉平静",
    )
    assert (
        subjective["context_facts"][0]["value"] == "感觉平静"
        and subjective["facts"][0]["value"] == 120
    )
    assert subjective["context_question"] and subjective["conflict_status"] == "none"


def test_e18_forecast_variance_confidence_and_exact_cutoff(calibrated):
    send, read, phone, sample, poll, clock, sql, _ = calibrated
    send([sample(0, "hrv", rmssd=36, worn=True)], context_refs=phone())
    original = clock[0]
    count = sql.execute("select count(*) from watch_contributions").fetchone()
    for age, pct in [
        (4, 94),
        (5, 87),
        (19, 87),
        (20, 78),
        (29, 78),
        (30, 80),
        (31, 80),
    ]:
        clock[0] = original + timedelta(seconds=age)
        r = read()
        assert r["confidence_pct"] == pct and r["degradation_level"] == (
            0 if age < 5 else 1
        )
        if 5 <= age < 30:
            assert r["imputed_flags"][0]["prediction_variance"] == pytest.approx(
                0.4 + 0.2 * age
            )
            assert r["imputed_flags"][0]["origin"] == "predicted"
        else:
            assert r["imputed_flags"] == []
        assert r["safety_action"] is None and poll() is None
    assert sql.execute("select count(*) from watch_contributions").fetchone() == count
    assert sql.execute(
        "select count(*) from health_facts where status='predicted'"
    ).fetchone() == (0,)


@pytest.mark.parametrize(
    "barrier",
    [
        {"worn": False},
        {"activity_state": "exercise"},
        {"rmssd": 36, "signal_quality": 0.1},
        {"activity_state": "unknown"},
    ],
)
def test_e18_continuity_break_persists(calibrated, barrier):
    send, read, phone, sample, _, clock, *_ = calibrated
    send([sample(0, "hrv", rmssd=36, worn=True)], context_refs=phone())
    clock[0] += timedelta(seconds=7)
    assert read()["imputed_flags"]
    send([sample(0, "break", **barrier)])
    assert read()["imputed_flags"] == []
    assert (
        send([sample(0, "hr-replacement", hr=155, worn=True)], device_id="replacement")[
            "imputed_flags"
        ]
        == []
    )


@pytest.mark.parametrize(
    "fault",
    [
        "absent",
        "version",
        "singular",
        "indefinite",
        "zero",
        "missing_pattern",
        "nonfinite",
        "unidentifiable",
    ],
)
def test_e27_invalid_calibration_fails_closed(calibrated, monkeypatch, fault):
    send, _, phone, sample, _, _, _, install = calibrated
    spec = calibration()
    p = spec["patterns"][0]
    ids = phone()
    if fault == "absent":
        monkeypatch.setattr(settings, "health_calibration_path", None)
    else:
        if fault == "version":
            spec["algorithm_version"] = "old"
        elif fault == "missing_pattern":
            spec["patterns"].remove(p)
        elif fault == "unidentifiable":
            spec["features"]["pulse"]["slope"] = 0
        else:
            p["covariance"] = {
                "singular": [[1] * 3] * 3,
                "indefinite": [[1, 2, 0], [2, 1, 0], [0, 0, 1]],
                "zero": [[0] * 3] * 3,
                "nonfinite": [[float("nan"), 0, 0], [0, 1, 0], [0, 0, 1]],
            }[fault]
        install(spec)
    r = send([sample(0, "hrv", rmssd=36, worn=True)], context_refs=ids)
    assert (
        r["confidence_status"] == "uncalibrated"
        and r["confidence_pct"] is r["confidence_interval_pct"] is None
    )
    if fault in ("absent", "version", "nonfinite", "unidentifiable"):
        assert r["assessment"] is None and r["facts"]
    else:
        assert (
            r["assessment"]["weights"] == {"pulse": 1.0} and r["degradation_level"] == 2
        )


def test_e02_e04_irrelevant_weight_and_missing_anchor(calibrated):
    send, _, phone, sample, _, clock, *_ = calibrated
    full = send([sample(0, "hrv", rmssd=36, worn=True)], context_refs=phone())
    weight = send([sample(0, "scale", weight_kg=65)])
    assert weight["assessment"] == full["assessment"] and weight["confidence_pct"] == 94
    clock[0] += timedelta(seconds=1)
    missing = send([sample(0, "off", hr=None, steps=0)])
    assert (
        missing["degradation_level"] == 3
        and missing["assessment"] is missing["confidence_pct"] is None
    )


def test_e18_unvalidated_horizon_and_predicted_extreme(calibrated, monkeypatch):
    send, read, phone, sample, poll, clock, sql, _ = calibrated
    monkeypatch.setattr(settings, "health_calibration_path", None)
    send([sample(0, "hrv", rmssd=36, worn=True)], context_refs=phone())
    clock[0] += timedelta(seconds=5)
    data = read()
    assert data["imputed_flags"] == [] and data["assessment"] is None
    data = send(
        [sample(0, "forecast-alert", spo2={"value": 87, "origin": "predicted"})]
    )
    assert data["safety_action"] is None and poll() is None
    assert sql.execute(
        "select count(*) from watch_contributions where source_id like 'forecast-alert:%'"
    ).fetchone() == (0,)
    real = send([sample(0, "independent-spo2", spo2=87)])
    assert real["safety_action"]["action"] == "remeasure_now"


def test_e20_e24_reference_scope_and_ws_consistency(calibrated, lab):  # noqa: F811
    send, read, phone, _sample, _, _, sql, _ = calibrated
    client, headers, device, _ = lab
    ref = phone()
    initial = send(context_refs=ref)
    assert initial["confidence_pct"] == 80
    with client.websocket_connect(
        API + "/device/ws?device_id=watch", headers=device
    ) as ws:
        ws.send_json({"type": "sensor.vitals_window", "payload": {"context_refs": ref}})
        ack = ws.receive_json()["payload"]
        assert (
            ack["confidence_interval_pct"] == initial["confidence_interval_pct"]
            and ack["assessment"] == initial["assessment"]
        )
    demo = send(context_refs=ref, is_demo=True)
    guest = send(context_refs=ref, is_guest=True)
    assert not demo["evidence_ids"] and not guest["evidence_ids"]
    assert client.post(
        API + "/wearables/consent-revoke", headers=headers, json={}
    ).is_success
    assert read()["facts"] == [] and not send(context_refs=ref)["evidence_ids"]
    assert sql.execute("select count(*) from health_context_references").fetchone() == (
        0,
    )


def test_e18_explicit_packet_loss_is_prediction_only(calibrated):
    send, read, phone, sample, _, clock, _, _ = calibrated
    send([sample(0, "hrv", rmssd=36, worn=True)], context_refs=phone())
    clock[0] += timedelta(seconds=2)
    r = send(
        [
            sample(
                0,
                "missing",
                rmssd={"value": None, "missing_reason": "packet_loss"},
                worn=True,
            )
        ]
    )
    assert not any(f["metric"] == "rmssd" for f in r["facts"])
    assert (
        r["confidence_pct"] == 87 and r["imputed_flags"][0]["source_event_id"] == "hrv"
    )
    assert r["imputed_flags"] == read()["imputed_flags"]


def test_e18_e20_phone_history_retains_measurement_time(calibrated, lab):  # noqa: F811
    _, read, _, _, poll, clock, sql, _ = calibrated
    client, headers, _, _ = lab
    recorded = next(f for f in read()["facts"] if f["source_event_id"] == "hr-0")
    clock[0] += timedelta(minutes=10)
    from unittest.mock import patch

    from app.services.health import context

    sid = client.post(API + "/sessions/", headers=headers, json={}).json()["data"]["id"]
    with patch.object(context, "utcnow", lambda: clock[0]):
        r = client.post(
            f"{API}/sessions/{sid}/messages",
            headers=headers,
            json={
                "content": "最近身体状况怎么样？",
                "device_context": {
                    "device_id": "watch",
                    "context_refs": [recorded["id"], recorded["id"]],
                },
            },
        )
    assert r.is_success
    meta = next(
        json.loads(chunk.splitlines()[1][6:])
        for chunk in r.text.strip().split("\n\n")
        if chunk.startswith("event: response_meta")
    )
    recall = meta["health_basis"]["observed_facts"]
    assert sql.execute("select count(*) from health_context_references").fetchone() == (
        1,
    )
    assert (
        len(recall) == 1 and recall[0]["source_event_id"] == recorded["source_event_id"]
    )
    assert (
        recall[0]["measured_at"] == recorded["measured_at"]
        and recall[0]["origin"] == "observed"
    )
    assert not read()["imputed_flags"] and poll() is None


def test_e20_stale_observed_reference_drops_before_conflict(calibrated):
    send, _read, phone, sample, _, clock, _, _ = calibrated
    refs = phone(value=100)
    assert send(context_refs=refs)["conflict_status"] == "conflict_unresolved"
    clock[0] += timedelta(seconds=60)
    data = send([sample(0, "new-pulse", hr=72, worn=True)])
    assert data["confidence_pct"] == 68 and data["degradation_level"] == 2
    assert data["conflict_status"] == "none" and all(
        e["feature"] != "phone" for e in data["fusion_evidence"]
    )


def test_e19_red_flag_independent_of_statistical_conflict(calibrated):
    send, _, phone, sample, *_ = calibrated
    r = send(
        [sample(0, "hrv", rmssd=36, worn=True)],
        context_refs=phone(102),
        symptoms="我现在呼吸困难",
    )
    assert r["degradation_level"] == 0 and r["conflict_status"] == "conflict_unresolved"
    assert (
        r["assessment"] is r["confidence_pct"] is None
        and r["safety_action"]["action"] == "emergency_help"
    )
    assert all(
        e["observed_value"] is not None and e["observed_unit"] and e["device_id"]
        for e in r["fusion_evidence"]
    )


@pytest.mark.parametrize(
    "height",
    [
        {"height_cm": 0},
        {"height_cm": 165, "height_unit": "in"},
        {"height_cm": {"value": 165, "unit": "mm"}},
    ],
)
def test_e23_height_units_preserve_weight(lab, safety_lab, height):  # noqa: F811
    client, headers, _, sql = lab
    post, sample, poll, clock, _ = safety_lab
    response = client.post(
        API + "/wearables/body-measurements",
        headers=headers,
        json={"measured_at": clock[0].isoformat(), "weight_kg": 65, **height},
    )
    assert response.is_success and response.json()["data"]["bmi"] is None
    data = post(sample(-1, "scale-unit", weight_kg=66, **height))
    assert data["degradation_level"] == 3 and data["confidence_pct"] is None
    assert data["body_trend"]["bmi"] is None and data["facts"][0]["value"] == 66
    assert sql.execute(
        "select weight_kg, height_cm, bmi from body_measurements order by weight_kg"
    ).fetchall() == [(65, None, None), (66, None, None)]
    assert poll() is None


def test_e25_failed_push_then_retry_and_poll(lab, safety_lab):  # noqa: F811
    from app.services.app_gateway import app_gateway

    post, sample, poll, _, sql = safety_lab
    uid = sql.execute("select id from users").fetchone()[0]

    class Disconnected:
        def __init__(self):
            self.query_params = {}
            self.attempts = 0

        async def send_json(self, message):
            self.attempts += 1
            raise OSError("test connection closed")

    ws = Disconnected()
    app_gateway.connect(uid, ws)
    try:
        row = sample(-1, "push-retry", hr=155)
        initial = post(row)
        retry = post(row)
        assert ws.attempts == 1 and retry["duplicate"]
        assert initial["event_id"] == retry["event_id"] == poll()["event_id"]
        assert sql.execute(
            "select count(*) from intervention_events where should_popup"
        ).fetchone() == (1,)
    finally:
        app_gateway.disconnect(uid, ws)


@pytest.mark.parametrize("barrier", [{"motion_artifact": True}, {"worn": False}])
def test_e09_e13_artifact_and_off_wrist(safety_lab, barrier):  # noqa: F811
    post, sample, poll, _, _ = safety_lab
    data = post(sample(-1, "unusable", spo2=87, steps=0, **barrier))
    assert data["degradation_level"] == 4 and not data["facts"]
    assert data["confidence_pct"] is data["assessment"] is None
    assert data["safety_action"]["action"] == "reacquire" and poll()


def test_e05_sleep_context_without_live_wearable(lab, safety_lab):  # noqa: F811
    client, headers, _, _ = lab
    _, sample, poll, *_ = safety_lab
    rows = [sample(-i * 86400 - 1, f"night-{i}", sleep_hours=6 + i) for i in range(3)]
    data = client.post(
        API + "/wearables/stream-window",
        headers=headers,
        json={
            "samples": rows,
            "device_id": "phone",
            "target": "sleep_3d",
            "reported_state": "感觉平静",
        },
    ).json()["data"]
    assert data["assessment"]["mean_hours"] == 7 and data["degradation_level"] == 2
    assert data["context_facts"][0]["value"] == "感觉平静"
    assert all(f["metric"] == "sleep_hours" for f in data["facts"])
    assert data["confidence_pct"] is None and poll() is None
