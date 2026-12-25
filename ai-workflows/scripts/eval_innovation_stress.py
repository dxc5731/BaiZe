"""Photo reliability and dual-channel replay for the follow-up BaiZe evaluation."""
from __future__ import annotations

import io
import json
from datetime import timedelta
from itertools import product

import matplotlib.pyplot as plt
import numpy as np
import pyarrow.parquet as pq
from PIL import Image, ImageEnhance, ImageFilter

from eval_innovations import (
    CIFAR, CLIP, CLASSES, START, Calibration, PhotoEncoder, bidmc_windows,
    classify_vectors, download, estimate, fuse_target, minimum_variance_simplex,
)
from app.workflows.photo_memory import PHOTO_LABELS

CIFAR100 = (
    "https://huggingface.co/datasets/uoft-cs/cifar100/resolve/"
    "refs%2Fconvert%2Fparquet/cifar100/test/0000.parquet"
)
OOD = ("clock", "keyboard", "lamp", "telephone", "apple", "orange", "bottle", "wardrobe")
GATES = {"off": (0.0, 0.0), "current": (0.21, 0.015)}


def photo_scores(encoder, table, ids, prototypes, transform):
    images = table["img"].take(ids).to_pylist()
    scores = []
    for i in range(0, len(images), 16):
        batch = []
        for row in images[i:i + 16]:
            with Image.open(io.BytesIO(row["bytes"])) as image:
                batch.append(transform(image.convert("RGB")))
        scores.extend(classify_vectors(encoder.encode_images(batch), prototypes))
    values = np.asarray(scores)
    rank = np.argsort(values, axis=1)[:, -2:]
    top = np.take_along_axis(values, rank, axis=1)
    return rank[:, 1], top[:, 1], top[:, 1] - top[:, 0]


def metrics(scores, gold, gate):
    labels, top, margin = scores
    selected = (top >= gate[0]) & (margin >= gate[1])
    count = int(selected.sum())
    out = {"n": len(labels), "accepted": count, "coverage": count / len(labels)}
    if gold is None:
        return out
    correct = int((selected & (labels == gold)).sum())
    return {**out, "correct": correct, "wrong": count - correct,
            "accuracy": correct / count if count else None, "correct_per_input": correct / len(labels)}


def photo_eval(cache, out):
    for prefix, name in (("", "tokenizer.json"), ("onnx/", "text_model_quantized.onnx"),
                         ("onnx/", "vision_model_quantized.onnx")):
        download(cache / "clip" / name, CLIP + prefix + name + "?download=true")
    known = pq.read_table(download(cache / "cifar-test.parquet", CIFAR))
    unknown = pq.read_table(download(cache / "cifar100-test.parquet", CIFAR100))
    names = json.loads(unknown.schema.metadata[b"huggingface"])["info"]["features"]["fine_label"]["names"]
    rng = np.random.default_rng(2027)

    def split_rows(labels, wanted, per_group):
        chosen = np.stack([rng.choice(np.flatnonzero(labels == label), 2 * per_group, replace=False)
                           for label in wanted])
        return chosen[:, :per_group].ravel(), chosen[:, per_group:].ravel()

    known_ids = split_rows(known["label"].to_numpy(), range(10), 25)
    ood_ids = split_rows(unknown["fine_label"].to_numpy(), [names.index(name) for name in OOD], 20)
    candidates = tuple(PHOTO_LABELS)
    encoder = PhotoEncoder(cache / "clip")
    prototypes = encoder.photo_prototypes
    conditions = {
        "clean": lambda image: image,
        "dark": lambda image: ImageEnhance.Brightness(image).enhance(0.35),
        "blur": lambda image: image.filter(ImageFilter.GaussianBlur(1.15)),
    }
    scored = {}
    gold = {}
    manifest = {}
    for split, k_ids, u_ids in zip(("dev", "test"), known_ids, ood_ids, strict=True):
        gold[split] = np.array([candidates.index(CLASSES[i]) for i in known["label"].take(k_ids).to_numpy()])
        scored[split] = {name: photo_scores(encoder, known, k_ids, prototypes, transform)
                         for name, transform in conditions.items()}
        scored[split]["outside_label_set"] = photo_scores(encoder, unknown, u_ids, prototypes, conditions["clean"])
        manifest[split] = {"cifar10_rows": k_ids.tolist(), "cifar100_rows": u_ids.tolist()}
        print("Photo", split, flush=True)

    # Select only on development data, with a coverage constraint on clean images.
    def dev_utility(gate):
        rows = [metrics(scored["dev"][name], gold["dev"], gate) for name in conditions]
        if rows[0]["coverage"] < 0.60:
            return -np.inf
        known_utility = np.mean([(r["correct"] - r["wrong"]) / r["n"] for r in rows])
        return float(known_utility - metrics(scored["dev"]["outside_label_set"], None, gate)["coverage"])

    grid = list(product((0.18, 0.20, 0.21, 0.22, 0.23, 0.24), (0.005, 0.01, 0.015, 0.02, 0.025)))
    selected = max([GATES["off"], *grid], key=dev_utility)
    gates = {**GATES, "tuned": selected}
    summary = {split: {name: {label: metrics(scores, gold[split] if name in conditions else None, gate)
                              for label, gate in gates.items()}
                       for name, scores in by_condition.items()} for split, by_condition in scored.items()}

    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.6), layout="constrained")
    colors = {"off": "#657c8a", "current": "#397fa4", "tuned": "#007e72"}
    for name, row in summary["test"].items():
        if name == "outside_label_set":
            continue
        for label, point in row.items():
            axes[0].scatter(100 * point["coverage"], 100 * point["accuracy"], color=colors[label],
                            marker={"clean": "o", "dark": "s", "blur": "^"}[name], s=55)
    handles = [plt.Line2D([], [], marker="o", color=col, linestyle="None", label=key)
               for key, col in colors.items()]
    formats = [plt.Line2D([], [], marker=m, color="#343c40", linestyle="None", label=key)
               for key, m in zip(conditions, ("o", "s", "^"), strict=True)]
    axes[0].legend(handles=handles + formats, ncols=2, frameon=False, fontsize=8, loc="lower left")
    axes[0].set(xlabel="Coverage (%)", ylabel="Accuracy among outputs (%)", title="Known categories")
    outside = summary["test"]["outside_label_set"]
    columns = axes[1].bar(list(gates), [100 * outside[g]["coverage"] for g in gates],
                         color=list(colors.values()), width=0.58)
    axes[1].bar_label(columns, fmt="%.1f%%", padding=3)
    axes[1].set(ylim=(0, 112), ylabel="Images assigned an in-vocabulary label (%)", title="Out-of-vocabulary categories")
    for ax in axes:
        ax.grid(axis="y", alpha=0.2)
        ax.set_axisbelow(True)
    fig.suptitle("Photo label gates under image degradation and unseen categories", fontweight="bold")
    fig.savefig(out / "ablation_photo.png", dpi=170, facecolor="white")
    plt.close(fig)
    return {"seed": 2027, "candidate_labels": candidates, "outside_classes": OOD,
            "thresholds": gates, "dev_clean_min_coverage": 0.60, "source_rows": manifest,
            "metrics": summary}


def calibrate(cache):
    records = [bidmc_windows(cache, i) for i in range(1, 54)]
    train, valid, test = [np.concatenate(records[a:b]) for a, b in ((0, 22), (22, 33), (33, 53))]
    train, valid, test = [rows[np.isfinite(rows).all(axis=1)] for rows in (train, valid, test)]
    residuals = train[:, :2] - train[:, 2:]
    bias = residuals.mean(axis=0)
    cov = np.cov(residuals, rowvar=False)
    weights, _ = minimum_variance_simplex(cov)
    names = ("pulse", "past_ecg")
    patterns = []
    for cols in ([0], [1], [0, 1]):
        val = valid[:, :2] - bias
        prediction = val[:, cols[0]] if len(cols) == 1 else val @ weights
        patterns.append(dict(features=[names[i] for i in cols],
                             covariance=cov[np.ix_(cols, cols)].tolist(),
                             validation={"hits": int((abs(prediction - valid[:, 2]) <= 3).sum()),
                                         "trials": len(valid)}))
    model = Calibration(
        schema_version=1, algorithm_version="baize-fusion-1", calibration_id="bidmc-ablation-hr",
        validation_dataset="BIDMC records 23–33", target="current_resting_load", activity="rest",
        window_s=120, delta_task=3, unit="bpm", conflict_cutoff=2.5, device_ids=["offline-replay"],
        features={name: dict(chain=chain, metric="hr", slope=1, intercept=0, bias=bias[i], fresh_s=90)
                  for i, (name, chain) in enumerate(zip(names, ("watch", "context"), strict=True))},
        patterns=patterns,
    )
    return model, test, weights


def replay_case(model, ungated, data, scenario):
    methods = ("current_only", "history_only", "equal_no_gate", "weighted_no_gate", "weighted_with_gate")
    errors = {method: [] for method in methods}
    rejected = {}
    for i, (pulse, past, gold) in enumerate(data):
        lag = 95 if scenario in {"history_stale", "both_unavailable"} else 60
        missing = scenario in {"pulse_dropout", "both_unavailable"}
        if scenario == "history_bias_15":
            past += 15 if i % 2 else -15
        candidates = {}
        for name, value, age in (("pulse", pulse, 0), ("past_ecg", past, lag)):
            if name == "pulse" and missing:
                continue
            origin = f"{i}:pulse" if scenario == "same_source" else f"{i}:{name}"
            fact = dict(measured_at=START - timedelta(seconds=age), activity_state="rest",
                        origin="observed", value=value, source_event_id=origin, id=f"{i}:{name}",
                        unit="bpm", device_id="offline-replay")
            row = estimate(name, model.features[name], fact, START, model.window_s, continuous=True)
            if row is not None:
                candidates[name] = row
        rows = list(candidates.values())
        gated = fuse_target(model, rows)
        raw = fuse_target(ungated, rows)
        reason = gated["fusion_reason"]
        rejected[reason] = rejected.get(reason, 0) + 1
        sole = [candidates[name].value if name in candidates else None for name in ("pulse", "past_ecg")]
        compatible = {entry["feature"] for entry in raw["fusion_evidence"]}
        predictions = (*sole,
                       float(np.mean([candidates[name].value for name in compatible])) if compatible else None,
                       raw["assessment"]["estimate"] if raw["assessment"] else None,
                       gated["assessment"]["estimate"] if gated["assessment"] else None)
        if scenario == "same_source":
            assert len(compatible) == 1 and predictions[-1] == sole[0]
        for method, value in zip(methods, predictions, strict=True):
            errors[method].append(abs(value - gold) if value is not None else None)
    common = [i for i, err in enumerate(errors["weighted_with_gate"]) if err is not None]
    result = {}
    for method, rows in errors.items():
        issued = [err for err in rows if err is not None]
        shared = [rows[i] for i in common if rows[i] is not None]
        large = sum(1 for err in issued if err > 3)
        result[method] = {
            "outputs": len(issued), "coverage": len(issued) / len(data), "error_over_3_bpm": large,
            "mae_on_outputs": float(np.mean(issued)) if issued else None,
            "mae_on_shared": float(np.mean(shared)) if shared else None, "shared_n": len(shared),
        }
    return {"n": len(data), "methods": result, "gated_reasons": rejected}


def physio_eval(cache, out):
    model, data, weights = calibrate(cache)
    ungated = model.model_copy(update={"conflict_cutoff": 1e6})
    scenarios = ("normal", "pulse_dropout", "history_stale", "history_bias_15",
                 "both_unavailable", "same_source")
    results = {name: replay_case(model, ungated, data, name) for name in scenarios}
    methods = ("current_only", "weighted_no_gate", "weighted_with_gate")
    colors = ("#657c8a", "#c48344", "#007e72")
    labels = ("Current only", "Weighted", "Weighted + gate")
    x = np.arange(len(scenarios))
    fig, axes = plt.subplots(2, 1, figsize=(10, 6.5), layout="constrained", sharex=True)
    for ax, metric, label, factor in ((axes[0], "coverage", "Output coverage (%)", 100),
                                      (axes[1], "error_over_3_bpm", "Outputs off by >3 bpm", 1)):
        for n, (method, name, color) in enumerate(zip(methods, labels, colors, strict=True)):
            values = [results[scenario]["methods"][method][metric] * factor for scenario in scenarios]
            ax.bar(x + (n - 1) * 0.24, values, width=0.23, label=name, color=color)
        ax.set_ylabel(label)
        ax.grid(axis="y", alpha=0.2)
        ax.set_axisbelow(True)
    axes[0].legend(frameon=False, ncols=3, loc="lower center")
    axes[1].set_xticks(x, ("Both fresh", "Current\nmissing", "History\nexpired", "History\n±15 bpm",
                           "Neither\nusable", "Shared\nsource"))
    fig.suptitle("BIDMC heart-rate replay with missing and conflicting inputs", fontweight="bold")
    fig.savefig(out / "ablation_physio.png", dpi=170, facecolor="white")
    plt.close(fig)
    return {"weights": weights.tolist(), "freshness_seconds": 90, "conflict_cutoff": 2.5, "scenarios": results}

