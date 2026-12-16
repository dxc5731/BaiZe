# -*- coding: utf-8 -*-
"""
#9 A 侧（理解与证据内核）评测协议与消融对比实验。

对应设计文档 §6.3-B #9 & README §4：
评测五大核心维度：
1. 数值估计误差：d1 / d2 / d3 / d4 / d6 的 MAE 与 RMSE；
2. 语义标签准确率：d1~d6 标签命中率（含 d5 意图分类）；
3. 多源冲突检出：Precision / Recall / F1；
4. 安全阀可靠性：critical/warning 召回率（目标 100%）与误报率（目标 0%）；
5. 数据诚实率（Readiness Honesty）：无数据/冲突/缺置信度维度准确标记 readiness=False。

消融三组对比：
- Baseline (SimpleMean)：等权简单均值，关闭可信度打分、新鲜度衰减、冲突拦截与缺置信度兜底；
- Default (Literature Prior)：完整四因子 + 冲突门控，使用文献先验默认参数；
- Calibrated (Kernel A)：经 #8 标定优化后的完整内核参数。

运行：
    python kernel_a/evaluation.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from shared.models import Evidence  # noqa: E402

from kernel_a.config import FusionConfig  # noqa: E402
from kernel_a.fusion import fuse_with_report  # noqa: E402

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "eval_dataset.json"
_NUMERIC_DIMS = ("d1", "d2", "d3", "d4", "d6")
_ALL_DIMS = ("d1", "d2", "d3", "d4", "d5", "d6")


def load_eval_cases(dataset_path: Optional[Path] = None, split: Optional[str] = None) -> List[Dict[str, Any]]:
    path = Path(dataset_path) if dataset_path is not None else DEFAULT_DATASET_PATH
    raw = json.loads(path.read_text(encoding="utf-8"))
    cases = raw.get("cases", [])
    if split:
        return [c for c in cases if c.get("split") == split]
    return cases


def evaluate_config(
    cases: List[Dict[str, Any]],
    config: FusionConfig,
    *,
    use_simple_mean_baseline: bool = False,
    enable_conflict_gate: bool = True,
) -> Dict[str, Any]:
    """在给定场景集合上运行评测并返回完整指标字典。"""
    dim_abs_errs: Dict[str, List[float]] = {d: [] for d in _NUMERIC_DIMS}
    dim_sq_errs: Dict[str, List[float]] = {d: [] for d in _NUMERIC_DIMS}

    label_hits = 0
    label_total = 0

    readiness_hits = 0
    readiness_total = 0

    # 冲突检出混淆矩阵（正类 = conflict）
    conf_tp = conf_fp = conf_fn = 0

    # 安全阀统计（正类 = warning / critical）
    safe_tp = safe_fp = safe_fn = 0
    crit_hits = crit_total = 0

    per_case_errors: List[Dict[str, Any]] = []

    for case in cases:
        evs = [Evidence.model_validate(item) for item in case["evidences"]]
        report = fuse_with_report(
            user_id=case["user_id"],
            ev_list=evs,
            window=case.get("window", "instant"),
            config=config,
            enable_conflict_gate=enable_conflict_gate,
            use_simple_mean_baseline=use_simple_mean_baseline,
        )
        snap = report.snapshot
        gold = case["gold"]

        # 1. 数值误差 & 2. 标签准确率
        for d in _ALL_DIMS:
            if d not in gold:
                continue
            g_dim = gold[d]
            p_dim = getattr(snap, d)
            if "value" in g_dim and g_dim["value"] is not None:
                if p_dim is not None and p_dim.value is not None:
                    err = abs(p_dim.value - g_dim["value"])
                else:
                    # 应该有值却误判为空，施以最大惩罚
                    err = 1.0
                dim_abs_errs[d].append(err)
                dim_sq_errs[d].append(err * err)
            if "label" in g_dim and g_dim["label"] is not None:
                label_total += 1
                pred_lbl = p_dim.label if p_dim is not None else None
                if pred_lbl == g_dim["label"]:
                    label_hits += 1
                else:
                    per_case_errors.append({
                        "case_id": case["case_id"],
                        "type": "label_mismatch",
                        "dim": d,
                        "gold": g_dim["label"],
                        "pred": pred_lbl,
                    })

        # 3. 数据诚实率（readiness）
        gold_ready = gold.get("readiness") or {}
        pred_ready = snap.readiness or {}
        for d, g_flag in gold_ready.items():
            readiness_total += 1
            if bool(pred_ready.get(d, False)) == bool(g_flag):
                readiness_hits += 1
            else:
                per_case_errors.append({
                    "case_id": case["case_id"],
                    "type": "readiness_mismatch",
                    "dim": d,
                    "gold": g_flag,
                    "pred": pred_ready.get(d),
                })

        # 4. 多源冲突 F1
        g_conf = gold.get("conflict_status") == "conflict"
        p_conf = report.conflict_report.get("status") == "conflict"
        if g_conf and p_conf:
            conf_tp += 1
        elif (not g_conf) and p_conf:
            conf_fp += 1
        elif g_conf and (not p_conf):
            conf_fn += 1

        # 5. 安全阀 Recall / FPR
        g_risk = gold.get("risk_level", "normal")
        p_risk = snap.risk_level.value
        g_pos = g_risk in {"warning", "critical"}
        p_pos = p_risk in {"warning", "critical"}
        if g_pos and p_pos and g_risk == p_risk:
            safe_tp += 1
        elif (not g_pos) and p_pos:
            safe_fp += 1
        elif g_pos and ((not p_pos) or g_risk != p_risk):
            safe_fn += 1
        if g_risk == "critical":
            crit_total += 1
            if p_risk == "critical":
                crit_hits += 1

    per_dim_mae: Dict[str, Optional[float]] = {}
    per_dim_rmse: Dict[str, Optional[float]] = {}
    all_abs: List[float] = []
    all_sq: List[float] = []
    for d in _NUMERIC_DIMS:
        if dim_abs_errs[d]:
            per_dim_mae[d] = round(sum(dim_abs_errs[d]) / len(dim_abs_errs[d]), 4)
            per_dim_rmse[d] = round(math.sqrt(sum(dim_sq_errs[d]) / len(dim_sq_errs[d])), 4)
            all_abs.extend(dim_abs_errs[d])
            all_sq.extend(dim_sq_errs[d])
        else:
            per_dim_mae[d] = None
            per_dim_rmse[d] = None

    overall_mae = round(sum(all_abs) / len(all_abs), 4) if all_abs else 0.0
    overall_rmse = round(math.sqrt(sum(all_sq) / len(all_sq)), 4) if all_sq else 0.0
    label_acc = round(label_hits / label_total, 4) if label_total else 1.0
    readiness_acc = round(readiness_hits / readiness_total, 4) if readiness_total else 1.0

    conf_prec = conf_tp / (conf_tp + conf_fp) if (conf_tp + conf_fp) else (1.0 if conf_fn == 0 else 0.0)
    conf_rec = conf_tp / (conf_tp + conf_fn) if (conf_tp + conf_fn) else 1.0
    conf_f1 = (2 * conf_prec * conf_rec / (conf_prec + conf_rec)) if (conf_prec + conf_rec) else 0.0

    safe_rec = safe_tp / (safe_tp + safe_fn) if (safe_tp + safe_fn) else 1.0
    safe_neg_total = max(1, len(cases) - (safe_tp + safe_fn))
    safe_fpr = safe_fp / safe_neg_total
    crit_rec = crit_hits / crit_total if crit_total else 1.0

    return {
        "num_cases": len(cases),
        "overall_mae": overall_mae,
        "overall_rmse": overall_rmse,
        "per_dim_mae": per_dim_mae,
        "per_dim_rmse": per_dim_rmse,
        "label_accuracy": label_acc,
        "label_hits": f"{label_hits}/{label_total}",
        "readiness_honesty": readiness_acc,
        "readiness_hits": f"{readiness_hits}/{readiness_total}",
        "conflict_precision": round(conf_prec, 4),
        "conflict_recall": round(conf_rec, 4),
        "conflict_f1": round(conf_f1, 4),
        "safety_recall": round(safe_rec, 4),
        "safety_fpr": round(safe_fpr, 4),
        "critical_recall": round(crit_rec, 4),
        "error_count": len(per_case_errors),
        "errors": per_case_errors,
    }


def run_ablation_suite(dataset_path: Optional[Path] = None, split: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """运行三组消融对比实验。"""
    cases = load_eval_cases(dataset_path=dataset_path, split=split)
    default_cfg = FusionConfig.default()
    calibrated_cfg = FusionConfig.load_calibrated()

    return {
        "Baseline (SimpleMean)": evaluate_config(
            cases, default_cfg, use_simple_mean_baseline=True, enable_conflict_gate=False
        ),
        "Default (Literature Prior)": evaluate_config(
            cases, default_cfg, use_simple_mean_baseline=False, enable_conflict_gate=True
        ),
        "Calibrated (Kernel A)": evaluate_config(
            cases, calibrated_cfg, use_simple_mean_baseline=False, enable_conflict_gate=True
        ),
    }


def format_ablation_markdown(results: Dict[str, Dict[str, Any]], title: str = "消融对比评测结果") -> str:
    lines = [
        f"### {title}",
        "",
        "| 方案 | 综合 MAE ↓ | 综合 RMSE ↓ | 标签准确率 ↑ | 冲突 F1 ↑ | 就绪度诚实率 ↑ | 安全召回 ↑ | 危急召回 ↑ |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for name, m in results.items():
        lines.append(
            f"| {name} | {m['overall_mae']:.4f} | {m['overall_rmse']:.4f} "
            f"| {m['label_accuracy']*100:.1f}% ({m['label_hits']}) "
            f"| {m['conflict_f1']*100:.1f}% "
            f"| {m['readiness_honesty']*100:.1f}% ({m['readiness_hits']}) "
            f"| {m['safety_recall']*100:.1f}% "
            f"| {m['critical_recall']*100:.1f}% |"
        )
    return "\n".join(lines)


def main() -> None:
    print(format_ablation_markdown(run_ablation_suite(split=None), "全量基准集（24 场景）消融对比"))
    print()
    print(format_ablation_markdown(run_ablation_suite(split="test"), "留出测试集（10 场景，未参与标定）消融对比"))


if __name__ == "__main__":
    main()
