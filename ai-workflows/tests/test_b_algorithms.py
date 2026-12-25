# -*- coding: utf-8 -*-
"""B 侧算法单元测试（#4 姿态 / #5 意象共鸣 / #6 时机闸门 / #7 红旗多模态）。

运行：python -m unittest ai-workflows.tests.test_b_algorithms -v
或：  python -m unittest discover -s ai-workflows/tests -p "test_b_algorithms.py" -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

AI_DIR = Path(__file__).resolve().parent.parent          # ai-workflows/
if str(AI_DIR) not in sys.path:
    sys.path.insert(0, str(AI_DIR))
BACKEND_DIR = AI_DIR.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from b_algorithms import (  # noqa: E402
    POSTURES, classify_posture_features, infer_gaze_posture, evaluate_posture_accuracy,
    match_imagery, load_photo_library,
    decide_intervention, can_intervene, score_state_need,
    InterventionMode, InterventionType, Channel,
    DEFAULT_INTERVENTION_MODE, MAX_INTERVENTIONS_24H,
    detect_red_flag,
)
from b_algorithms.models import (  # noqa: E402
    Evidence, Dim, Source, Modality, ConsentScope, Producer,
    DimState, StateSnapshot, RiskLevel,
)


def _mk_text_evidence(text, type_="emotion_text", user_id="u_t"):
    return Evidence(evidence_id="evt_t", user_id=user_id, ts="2026-12-14T09:00:00+08:00",
                    source=Source.app, modality=Modality.text, type=type_,
                    dimension=Dim.d1, claim=text, value={"text": text},
                    confidence=0.6, consent_scope=ConsentScope.full, producer=Producer.legacy)


def _mk_physio(**value):
    return Evidence(evidence_id="evt_p", user_id="u_t", ts="2026-12-14T09:00:00+08:00",
                    source=Source.watch, modality=Modality.physio, type="heart_rate",
                    dimension=Dim.d2, claim="体征", value=value,
                    confidence=0.8, consent_scope=ConsentScope.local_only, producer=Producer.device)


class GazePostureTests(unittest.TestCase):
    def test_classify_known_feature_sets(self):
        quiet = {"brightness": 0.45, "contrast": 0.05, "saturation": 0.10,
                 "edge_density": 0.04, "whitespace": 0.05, "warmth": 0.0}
        self.assertEqual(classify_posture_features(quiet)[0], "quiet")

        openf = {"brightness": 0.90, "contrast": 0.08, "saturation": 0.20,
                 "edge_density": 0.05, "whitespace": 0.60, "warmth": 0.0}
        self.assertEqual(classify_posture_features(openf)[0], "open")

        farewell = {"brightness": 0.35, "contrast": 0.12, "saturation": 0.55,
                    "edge_density": 0.15, "whitespace": 0.15, "warmth": 0.25}
        self.assertEqual(classify_posture_features(farewell)[0], "farewell")

    def test_infer_from_synthetic_image(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sky.png"
            Image.new("RGB", (64, 64), (220, 235, 245)).save(p)
            ev = infer_gaze_posture(str(p), user_id="u1")
            self.assertEqual(ev.type, "gaze_posture")
            self.assertEqual(ev.dimension, Dim.d1)
            self.assertEqual(ev.producer, Producer.B)
            self.assertIn(ev.value["posture"], POSTURES)
            self.assertTrue(0.3 <= ev.confidence <= 0.85)

    def test_evaluate_accuracy_with_self_consistent_manifest(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            img = d / "p.png"
            Image.new("RGB", (64, 64), (200, 210, 220)).save(img)
            lab, _ = classify_posture_features(
                __import__("b_algorithms.gaze_posture", fromlist=["extract_features"]).extract_features(str(img))
            )
            manifest = d / "manifest.json"
            manifest.write_text(json.dumps([
                {"photo_id": "p1", "file": "p.png", "expected_posture": lab}
            ], ensure_ascii=False), encoding="utf-8")
            res = evaluate_posture_accuracy(str(manifest), str(d))
            self.assertEqual(res["total"], 1)
            self.assertEqual(res["accuracy"], 1.0)

    def test_evaluate_accuracy_skips_missing(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            manifest = d / "manifest.json"
            manifest.write_text(json.dumps([
                {"photo_id": "x", "file": "nope.jpg", "expected_posture": "quiet"}
            ]), encoding="utf-8")
            res = evaluate_posture_accuracy(str(manifest), str(d))
            self.assertEqual(res["total"], 0)
            self.assertIsNone(res["accuracy"])


class ImageryResonanceTests(unittest.TestCase):
    def _snapshot(self, value, label):
        return StateSnapshot(snapshot_id="s1", user_id="u1", ts="2026-12-14T09:00:00+08:00",
                             d1=DimState(value=value, confidence=0.8, label=label))

    def test_match_returns_sorted_and_filtered(self):
        snap = self._snapshot(-0.2, "tense")   # 效价低、唤醒高
        lib = [
            {"photo_id": "a", "file": "a.jpg", "posture": "hurried"},
            {"photo_id": "b", "file": "b.jpg", "posture": "quiet"},
            {"photo_id": "c", "file": "c.jpg", "posture": "open"},
        ]
        out = match_imagery(snap, lib, top_k=3, threshold=0.55)
        self.assertTrue(out)
        scores = [e.value["score"] for e in out]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(out[0].value["posture"], "hurried")
        for e in out:
            self.assertEqual(e.type, "imagery_match")
            self.assertEqual(e.dimension, Dim.d1)

    def test_load_photo_library(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            mp = d / "m.json"
            mp.write_text(json.dumps([{"photo_id": "p", "file": "p.jpg",
                                       "expected_posture": "open"}]), encoding="utf-8")
            lib = load_photo_library(str(mp), str(d))
            self.assertEqual(lib[0]["posture"], "open")


class TimingGateTests(unittest.TestCase):
    def _snap(self, **dims):
        return StateSnapshot(snapshot_id="s", user_id="u", ts="t", **dims)

    def test_default_mode_is_gentle(self):
        self.assertEqual(DEFAULT_INTERVENTION_MODE, InterventionMode.gentle)
        r = decide_intervention()
        self.assertTrue(r["allowed"])
        self.assertEqual(r["channel"], Channel.card_vibrate.value)
        self.assertEqual(r["reason"], "mode_gentle")

    def test_mode_matrix(self):
        for t in (InterventionType.body, InterventionType.emotion, InterventionType.care):
            r = decide_intervention(InterventionMode.silent, t)
            self.assertFalse(r["allowed"])
            self.assertEqual(r["channel"], Channel.none.value)
            self.assertEqual(r["reason"], "mode_silent")

            r = decide_intervention(InterventionMode.gentle, t)
            self.assertTrue(r["allowed"])
            self.assertEqual(r["channel"], Channel.card_vibrate.value)
            self.assertEqual(r["reason"], "mode_gentle")

            r = decide_intervention(InterventionMode.open, t)
            self.assertTrue(r["allowed"])
            self.assertEqual(r["channel"], Channel.voice.value)
            self.assertEqual(r["reason"], "mode_open")

        # open 允许情绪，但高敏感不语音
        r = decide_intervention(InterventionMode.open, InterventionType.emotion, sensitive=True)
        self.assertTrue(r["allowed"])
        self.assertEqual(r["channel"], Channel.card_vibrate.value)
        self.assertEqual(r["reason"], "mode_open_sensitive")
        # 字符串入参也接受
        self.assertEqual(decide_intervention("gentle", "emotion")["channel"],
                         Channel.card_vibrate.value)

    def test_critical_bypasses_silent_and_soft_gates(self):
        ctx = {"presence": False, "cooldown_remaining_s": 999, "dnd": True,
               "recent_interventions_24h": 99}
        r = decide_intervention(InterventionMode.silent, InterventionType.safety_critical, context=ctx)
        self.assertTrue(r["allowed"])
        self.assertTrue(r["bypass"])
        self.assertEqual(r["channel"], Channel.private_push.value)
        self.assertEqual(r["reason"], "safety_critical_bypass")

        snap = self._snap()
        snap.risk_level = RiskLevel.critical
        r2 = decide_intervention(InterventionMode.silent, InterventionType.body,
                                 context=ctx, snapshot=snap)
        self.assertTrue(r2["allowed"])
        self.assertTrue(r2["bypass"])
        self.assertEqual(r2["channel"], Channel.private_push.value)

    def test_soft_gates_block_non_critical(self):
        cases = [
            ({"presence": False}, "not_present"),
            ({"cooldown_remaining_s": 60}, "cooldown"),
            ({"dnd": True}, "dnd"),
            ({"recent_interventions_24h": MAX_INTERVENTIONS_24H}, "over_freq"),
        ]
        for ctx, reason in cases:
            r = decide_intervention(InterventionMode.gentle, InterventionType.body, context=ctx)
            self.assertFalse(r["allowed"])
            self.assertEqual(r["channel"], Channel.none.value)
            self.assertEqual(r["reason"], reason)
        self.assertFalse(can_intervene("silent", "emotion"))

    def test_legacy_score_is_optional_intensity_only(self):
        snap = self._snap(d2=DimState(value=0.9, confidence=0.9))
        need, why = score_state_need(snap)
        self.assertGreater(need, 0.0)
        self.assertIn("d2_load", why)


class RedFlagFusionTests(unittest.TestCase):
    def test_text_self_harm_critical(self):
        ev = detect_red_flag([_mk_text_evidence("我真的不想活了，撑不下去")])
        self.assertIsNotNone(ev)
        self.assertEqual(ev.dimension, Dim.safety)
        self.assertEqual(ev.type, "red_flag")
        self.assertEqual(ev.value["level"], "critical")

    def test_physio_critical(self):
        ev = detect_red_flag([_mk_physio(hr=165)])
        self.assertIsNotNone(ev)
        self.assertEqual(ev.value["level"], "critical")

    def test_voice_plus_physio_warning(self):
        voice = Evidence(evidence_id="v", user_id="u", ts="t", source=Source.app,
                         modality=Modality.voice, type="emotion_voice", dimension=Dim.d1,
                         claim="语音", value={"instability": 0.8}, confidence=0.7,
                         consent_scope=ConsentScope.full, producer=Producer.B)
        ev = detect_red_flag([voice, _mk_physio(hr=120)])
        self.assertIsNotNone(ev)
        self.assertIn(ev.value["level"], ("warning", "critical"))

    def test_benign_none(self):
        self.assertIsNone(detect_red_flag([_mk_text_evidence("今天挺好的，就是有点累")]))

    def test_single_moderate_hr_ignored(self):
        self.assertIsNone(detect_red_flag([_mk_physio(hr=130)]))

    def test_sustained_moderate_hr_critical(self):
        ev = detect_red_flag([_mk_physio(hr=128), _mk_physio(hr=132)])
        self.assertIsNotNone(ev)
        self.assertEqual(ev.value["level"], "critical")
        self.assertTrue(any("hr_sustained" in s for s in ev.value["signals"]))

    def test_low_spo2_critical(self):
        ev = detect_red_flag([_mk_physio(spo2=88)])
        self.assertIsNotNone(ev)
        self.assertEqual(ev.value["level"], "critical")

    def test_emergency_flag_critical(self):
        ev = detect_red_flag([_mk_physio(emergency=True)])
        self.assertIsNotNone(ev)
        self.assertEqual(ev.value["level"], "critical")

    def test_negated_self_harm_no_flag(self):
        self.assertIsNone(detect_red_flag([_mk_text_evidence("我不会自杀的，就是最近有点累")]))

    def test_voice_alone_warning_not_critical(self):
        voice = Evidence(evidence_id="v2", user_id="u", ts="t", source=Source.app,
                         modality=Modality.voice, type="emotion_voice", dimension=Dim.d1,
                         claim="语音", value={"instability": 0.8}, confidence=0.7,
                         consent_scope=ConsentScope.full, producer=Producer.B)
        ev = detect_red_flag([voice])
        self.assertIsNotNone(ev)
        self.assertEqual(ev.value["level"], "warning")


if __name__ == "__main__":
    unittest.main()
