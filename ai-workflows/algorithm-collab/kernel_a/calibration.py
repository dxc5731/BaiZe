# -*- coding: utf-8 -*-
"""
#8 各维阈值与融合权重标定引擎（A 侧：理解与证据内核）。

设计原则：
1. 严格区分标定集（split="train"，14 场景）与留出测试集（split="test"，10 场景），杜绝信息泄露；
2. 采用多轮带 L2 先验正则化的坐标下降搜索（Coordinate Descent），确保标定参数既贴合样本，
   又不偏离生理/心理文献常模；
3. 将标定结果与留出集泛化指标固化至 kernel_a/calibrated_params.json，实现 100% 可复现。

运行：
    python kernel_a/calibration.py
"""
from __future__ import annotations

import copy
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from kernel_a.config import CALIBRATED_PARAMS_PATH, FusionConfig  # noqa: E402
from kernel_a.evaluation import evaluate_config, load_eval_cases  # noqa: E402

TZ_SHANGHAI = timezone(timedelta(hours=8))


def _joint_loss(metrics: Dict[str, Any], l2_reg: float = 0.0) -> float:
    """
    联合标定损失函数：
    L = MAE + 0.35*(1 - LabelAcc) + 0.50*(1 - ConflictF1) + 0.45*(1 - ReadinessHonesty)
        + 2.0*(1 - SafetyRecall) + 0.015 * L2_prior_penalty
    """
    return (
        metrics["overall_mae"]
        + 0.35 * (1.0 - metrics["label_accuracy"])
        + 0.50 * (1.0 - metrics["conflict_f1"])
        + 0.45 * (1.0 - metrics["readiness_honesty"])
        + 2.00 * (1.0 - metrics["safety_recall"])
        + 0.015 * l2_reg
    )


def _get_nested(cfg: FusionConfig, dotted_key: str) -> float:
    parts = dotted_key.split(".")
    cur: Any = cfg
    for p in parts:
        if isinstance(cur, dict):
            cur = cur[p]
        else:
            cur = getattr(cur, p)
    return float(cur)


def _set_nested(cfg: FusionConfig, dotted_key: str, val: float) -> None:
    parts = dotted_key.split(".")
    cur: Any = cfg
    for p in parts[:-1]:
        cur = cur[p] if isinstance(cur, dict) else getattr(cur, p)
    last = parts[-1]
    if isinstance(cur, dict):
        cur[last] = round(float(val), 4)
    else:
        setattr(cur, last, round(float(val), 4))


# 可标定超参数搜索空间：(字段路径, 候选网格值)
SEARCH_SPACE: List[Tuple[str, List[float]]] = [
    # d1 权重与唤醒边界
    ("d1.type_weights.gaze_posture", [0.20, 0.28, 0.32, 0.40]),
    ("d1.high_arousal_threshold", [0.64, 0.66, 0.68, 0.70, 0.72]),
    # d2 压力负荷子权重与分级阈值
    ("d2.w_hr", [0.32, 0.38, 0.42, 0.48, 0.54]),
    ("d2.w_hrv", [0.22, 0.28, 0.33, 0.38]),
    ("d2.w_stress", [0.22, 0.28, 0.32, 0.38]),
    ("d2.high_load_threshold", [0.64, 0.66, 0.68, 0.70]),
    ("d2.moderate_load_threshold", [0.40, 0.43, 0.45, 0.48]),
    # d3 睡眠子权重与阈值
    ("d3.w_duration", [0.45, 0.50, 0.55, 0.60]),
    ("d3.w_efficiency", [0.20, 0.25, 0.30]),
    ("d3.w_architecture", [0.15, 0.20, 0.25, 0.30]),
    ("d3.debt_threshold", [0.44, 0.48, 0.52]),
    ("d3.well_rested_threshold", [0.70, 0.72, 0.75]),
    # d4 精力子权重、活动基线与阈值
    ("d4.activity_baseline_floor", [0.30, 0.34, 0.38, 0.42]),
    ("d4.w_vas", [0.42, 0.48, 0.55, 0.62]),
    ("d4.w_activity", [0.25, 0.32, 0.38, 0.45]),
    ("d4.low_energy_threshold", [0.43, 0.45, 0.48]),
    ("d4.energetic_threshold", [0.68, 0.70, 0.74]),
    # #3 冲突阈值
    ("conflict.intra_thresholds.d1", [0.48, 0.52, 0.55, 0.60]),
    ("conflict.intra_thresholds.d2", [0.30, 0.35, 0.40]),
    ("conflict.mind_body_stress_min", [0.65, 0.68, 0.70, 0.74]),
]


def _l2_prior_distance(cfg: FusionConfig, prior: FusionConfig) -> float:
    return sum((_get_nested(cfg, k) - _get_nested(prior, k)) ** 2 for k, _ in SEARCH_SPACE)


def calibrate_config(
    dataset_path: Path | None = None,
    max_rounds: int = 3,
    save_path: Path | None = CALIBRATED_PARAMS_PATH,
) -> Tuple[FusionConfig, Dict[str, Any]]:
    """
    在 train 标定集上执行多轮带先验正则化的坐标下降优化，并在留出 test 集上验证泛化性。
    """
    train_cases = load_eval_cases(dataset_path=dataset_path, split="train")
    test_cases = load_eval_cases(dataset_path=dataset_path, split="test")

    prior_cfg = FusionConfig.default()
    best_cfg = copy.deepcopy(prior_cfg)
    best_train_metrics = evaluate_config(train_cases, best_cfg)
    best_loss = _joint_loss(best_train_metrics, 0.0)
    initial_loss = best_loss

    history: List[Dict[str, Any]] = []

    for round_idx in range(1, max_rounds + 1):
        improved = False
        for key, grid in SEARCH_SPACE:
            current_val = _get_nested(best_cfg, key)
            best_val = current_val
            for cand in grid:
                if abs(cand - current_val) < 1e-9:
                    continue
                trial_cfg = copy.deepcopy(best_cfg)
                _set_nested(trial_cfg, key, cand)
                m = evaluate_config(train_cases, trial_cfg)
                l2 = _l2_prior_distance(trial_cfg, prior_cfg)
                loss = _joint_loss(m, l2)
                if loss + 1e-6 < best_loss:
                    best_loss = loss
                    best_val = cand
                    best_cfg = trial_cfg
                    best_train_metrics = m
                    improved = True
            if abs(best_val - current_val) >= 1e-9:
                history.append({
                    "round": round_idx,
                    "param": key,
                    "from": current_val,
                    "to": best_val,
                    "train_loss": round(best_loss, 5),
                    "train_mae": best_train_metrics["overall_mae"],
                })
        if not improved:
            break

    best_cfg.config_version = "1.0-calibrated"
    prior_test_metrics = evaluate_config(test_cases, prior_cfg)
    cal_test_metrics = evaluate_config(test_cases, best_cfg)

    metadata = {
        "calibrated_at": datetime.now(TZ_SHANGHAI).isoformat(timespec="seconds"),
        "method": "L2-regularized coordinate descent on train split (14 cases) with held-out test validation (10 cases)",
        "train_cases": len(train_cases),
        "test_cases": len(test_cases),
        "initial_train_loss": round(initial_loss, 5),
        "final_train_loss": round(best_loss, 5),
        "train_metrics_after": {k: v for k, v in best_train_metrics.items() if k != "errors"},
        "test_metrics_before": {k: v for k, v in prior_test_metrics.items() if k != "errors"},
        "test_metrics_after": {k: v for k, v in cal_test_metrics.items() if k != "errors"},
        "updates": history,
    }

    if save_path is not None:
        best_cfg.save_to_file(save_path, metadata=metadata)

    return best_cfg, metadata


def main() -> None:
    cfg, meta = calibrate_config()
    print(f"标定完成 -> {CALIBRATED_PARAMS_PATH}")
    print(f"训练联合损失：{meta['initial_train_loss']:.5f} -> {meta['final_train_loss']:.5f}")
    print(f"调整参数数量：{len(meta['updates'])}")
    for u in meta["updates"]:
        print(f"  [R{u['round']}] {u['param']}: {u['from']} -> {u['to']} (MAE={u['train_mae']:.4f})")
    print(
        f"留出测试集 MAE：{meta['test_metrics_before']['overall_mae']:.4f} "
        f"-> {meta['test_metrics_after']['overall_mae']:.4f} | "
        f"标签准确率：{meta['test_metrics_before']['label_accuracy']*100:.1f}% "
        f"-> {meta['test_metrics_after']['label_accuracy']*100:.1f}%"
    )


if __name__ == "__main__":
    main()
