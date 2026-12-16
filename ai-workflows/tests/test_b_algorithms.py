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
    should_intervene, score_state_need, DEFAULT_THRESHOLDS,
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

    def test_critical_always_open(self):
        snap = self._snap(d1=DimState(value=-0.9, confidence=0.9))
        snap.risk_level = RiskLevel.critical
        r = should_intervene(snap, {"dnd": True, "cooldown_remaining_s": 999})
        self.assertTrue(r["open"])
        self.assertEqual(r["level"], "high")
        self.assertEqual(r["reason"], "risk_critical")

    def test_high_need_opens(self):
        snap = self._snap(
            d2=DimState(value=0.9, confidence=0.8),
            d1=DimState(value=-0.9, confidence=0.8),
            d4=DimState(value=0.2, confidence=0.8),
        )
        need, _ = score_state_need(snap)
        self.assertGreaterEqual(need, DEFAULT_THRESHOLDS["mid"])
        r = should_intervene(snap, {})
        self.assertTrue(r["open"])

    def test_hard_gates(self):
        snap = self._snap(d2=DimState(value=0.9, confidence=0.9))
        self.assertEqual(should_intervene(snap, {"presence": False})["reason"], "not_present")
        self.assertEqual(should_intervene(snap, {"cooldown_remaining_s": 60})["reason"], "cooldown")
        self.assertEqual(should_intervene(snap, {"dnd": True})["reason"], "dnd")
        self.assertEqual(should_intervene(snap, {"recent_interventions_24h": 5})["reason"], "over_freq")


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


if __name__ == "__main__":
    unittest.main()
