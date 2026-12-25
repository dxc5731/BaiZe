"""Reproducible public-data checks for the three BaiZe algorithm paths."""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pyarrow.parquet as pq
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "ai-workflows/algorithm-collab")]
from app.workflows.contracts import MemoryEdgeItem, MemoryItem
from app.workflows.memory_embedding import MemoryEmbeddingService
from app.workflows.memory_timeline import retrieve_memory_timelines
from app.workflows.photo_memory import PhotoEncoder, classify_vectors
from health_kernel.calibration import Calibration
from health_kernel.target_fusion import estimate, fuse_target, minimum_variance_simplex

CIFAR = "https://huggingface.co/datasets/uoft-cs/cifar10/resolve/refs%2Fconvert%2Fparquet/plain_text/test/0000.parquet"
LOCOMO = "https://raw.githubusercontent.com/snap-research/locomo/main/data/locomo10.json"
BIDMC = "https://physionet.org/files/bidmc/1.0.0/bidmc_csv/"
CLIP = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/6b7c523703ae26e39be4b03774966f8571c7f523/"
BGE = "https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/ea104dacec62c0de699686887e3f920caeb4f3e3/"
CLASSES = ("airplane", "automobile", "bird", "cat", "deer", "dog", "frog", "horse", "ship", "truck")
START = datetime(2020, 1, 1, tzinfo=timezone.utc)


def download(path, url):
    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".part")
    with httpx.stream("GET", url, timeout=60, follow_redirects=True) as response:
        response.raise_for_status()
        with temporary.open("wb") as stream:
            for chunk in response.iter_bytes(1 << 20):
                stream.write(chunk)
    temporary.replace(path)
    return path


def prepare_models(cache):
    items = [(cache / "clip" / name, CLIP + prefix + name + "?download=true") for prefix, name in (
        ("", "tokenizer.json"), ("onnx/", "text_model_quantized.onnx"),
        ("onnx/", "vision_model_quantized.onnx"),
    )]
    items += [(cache / "bge-en" / name, BGE + prefix + name + "?download=true") for prefix, name in (
        ("", "tokenizer.json"), ("onnx/", "model_quantized.onnx"),
    )]
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda item: download(*item), items))


def photo_eval(cache, per_class):
    path = download(cache / "cifar-test.parquet", CIFAR)
    table = pq.read_table(path, columns=["label", "img"])
    labels = table["label"].to_numpy()
    rng = np.random.default_rng(2026)
    ids = np.concatenate([rng.choice(np.flatnonzero(labels == i), per_class, replace=False)
                          for i in range(len(CLASSES))])
    encoder = PhotoEncoder(cache / "clip")
    data = table["img"].take(ids).to_pylist()
    vectors = []
    for start in range(0, len(data), 16):
        with_images = [Image.open(io.BytesIO(row["bytes"])) for row in data[start:start + 16]]
        try:
            vectors.extend(encoder.encode_images(with_images))
        finally:
            for image in with_images:
                image.close()
    vectors = np.asarray(vectors)
    single = classify_vectors(vectors, encoder.prototypes(CLASSES, ("a photo of a {}.",)))
    ensemble = classify_vectors(vectors, encoder.prototypes(CLASSES))
    rank = np.argsort(ensemble, axis=1)[:, ::-1]
    expected = labels[ids]
    correct = rank[:, 0] == expected
    sorted_scores = np.take_along_axis(ensemble, rank[:, :2], axis=1)
    accepted = (sorted_scores[:, 0] >= 0.21) & (sorted_scores[:, 0] - sorted_scores[:, 1] >= 0.015)
    return {
        "n": len(ids), "seed": 2026, "source_rows": ids.tolist(), "random_top1": 0.1,
        "single_prompt_top1": float(np.mean(single.argmax(axis=1) == expected)),
        "ensemble_top1": float(correct.mean()),
        "ensemble_top3": float(np.any(rank[:, :3] == expected[:, None], axis=1).mean()),
        "gate_coverage": float(accepted.mean()),
        "gate_accuracy": float(correct[accepted].mean()) if accepted.any() else None,
        "accuracy_by_class": {name: float(correct[expected == i].mean()) for i, name in enumerate(CLASSES)},
    }


def memory_edges(vectors, turns, sessions):
    # A label-free public-data proxy for proposed graph links.
    similarity = vectors @ vectors.T
    previous = np.array(sessions)[:, None] > np.array(sessions)[None, :]
    speakers = np.array([t["speaker"] for t in turns])
    similarity[~previous | (speakers[:, None] != speakers[None, :])] = -1
    candidates = similarity.argmax(axis=1)
    edges = []
    degree = np.zeros(len(turns), dtype=int)
    for i in sorted(range(len(turns)), key=lambda k: -similarity[k, candidates[k]]):
        j = candidates[i]
        if similarity[i, j] >= 0.76 and degree[i] < 2 and degree[j] < 2:
            degree[[i, j]] += 1
            edges.append(MemoryEdgeItem(src_memory_id=turns[j]["dia_id"],
                                        dst_memory_id=turns[i]["dia_id"], relation_type="SameTopic"))
    return edges


def embeddings(encoder, texts):
    return [row for i in range(0, len(texts), 32)
            for row in encoder.embed_texts_sync(texts[i:i + 32], is_query=False)]


def memory_eval(cache):
    data = json.loads(download(cache / "locomo10.json", LOCOMO).read_text(encoding="utf8"))
    model = MemoryEmbeddingService(cache / "bge-en")
    groups = ("Bigram", "Dense", "Dense + graph", "Dense + graph + gate")
    stats = {key: [] for key in groups}
    no_answer = {key: [] for key in groups}
    multi = {key: [] for key in groups}
    edge_count = 0
    for sample in data:
        convo = sample["conversation"]
        session_names = sorted((key for key in convo if re.fullmatch(r"session_\d+", key)),
                               key=lambda key: int(key.split("_")[1]))
        turns = [t for name in session_names for t in convo[name]]
        sessions = [i for i, name in enumerate(session_names) for t in convo[name]]
        texts = [f'{turn["speaker"]}: {turn["text"]}' for turn in turns]
        vectors = embeddings(model, texts)
        nodes = [MemoryItem(id=t["dia_id"], type="repeated_event", content=text, importance=0.5,
                            created_at=START + timedelta(minutes=i), embedding=vector)
                 for i, (t, text, vector) in enumerate(zip(turns, texts, vectors, strict=True))]
        edges = memory_edges(np.asarray(vectors, dtype=np.float32), turns, sessions)
        edge_count += len(edges)
        known = {node.id for node in nodes}
        questions = sample["qa"]
        queries = embeddings(model, ["Represent this sentence for searching relevant passages: " + q["question"]
                                     for q in questions])
        for q, vector in zip(questions, queries, strict=True):
            evidence = set(q.get("evidence", [])) & known
            negative = q["category"] == 5
            if not negative and not evidence:
                continue
            for key in groups:
                graph = "graph" in key
                gated = "gate" in key
                result = retrieve_memory_timelines(
                    q["question"], nodes, edges if graph else None,
                    top_k=3, max_timelines=3, use_vectors=key != "Bigram",
                    query_embedding=vector, use_lexical_bigram_only=True,
                    sim_threshold=0.54 if gated else -1, lexical_threshold=0,
                )
                if negative:
                    no_answer[key].append(not result.abstained)
                    continue
                # Keep the seed as first priority, then fill with related timeline nodes.
                if graph:
                    ids = []
                    for timeline in result.timelines:
                        seed = next(n for n in result.seed_nodes if n.id in {x.id for x in timeline.nodes})
                        ids.append(seed.id)
                        ids.extend(n.id for n in reversed(timeline.nodes) if n.id != seed.id)
                    selected = set(list(dict.fromkeys(ids))[:3])
                else:
                    selected = {n.id for n in result.seed_nodes[:3]}
                recall = len(evidence & selected) / len(evidence)
                stats[key].append(recall)
                if len(evidence) > 1:
                    multi[key].append(recall)
        print("LoCoMo", sample["sample_id"], flush=True)
    return {
        "dialogs": len(data), "answerable": len(stats[groups[0]]),
        "negative": len(no_answer[groups[0]]), "multi_evidence": len(multi[groups[0]]), "edges": edge_count,
        "recall_at_3": {key: float(np.mean(stats[key])) for key in groups},
        "multi_recall_at_3": {key: float(np.mean(multi[key])) for key in groups},
        "unanswerable_retrieval_rate": {key: float(np.mean(no_answer[key])) for key in groups},
    }


def bidmc_windows(cache, record):
    filename = f"bidmc_{record:02}_Numerics.csv"
    with download(cache / "bidmc" / filename, BIDMC + filename).open() as stream:
        rows = list(csv.DictReader(stream, skipinitialspace=True))
    values = np.array([[float(row.get(name) or "nan") for name in ("HR", "PULSE")] for row in rows])
    output = []
    for i in range(0, len(values) - 59, 60):
        window = values[i:i + 60]
        if np.isfinite(window).sum(axis=0).min() >= 45:
            output.append(np.median(window[np.isfinite(window[:, 0]), 0]))
        else:
            output.append(np.nan)
    windows = []
    for i in range(1, len(output)):
        now, previous = output[i], output[i - 1]
        pulse = values[i * 60:(i + 1) * 60, 1]
        if np.isfinite(now):
            windows.append((np.median(pulse[np.isfinite(pulse)]), previous, now))
    return np.asarray(windows).reshape(-1, 3)


def health_eval(cache):
    # Proxy target: one-minute ECG HR. Current pulse and prior ECG HR are two sources.
    with ThreadPoolExecutor(max_workers=8) as pool:
        records = list(pool.map(lambda i: bidmc_windows(cache, i), range(1, 54)))
    train, valid, test = [np.concatenate(records[a:b]) for a, b in ((0, 22), (22, 33), (33, 53))]
    train = train[np.isfinite(train).all(axis=1)]
    valid = valid[np.isfinite(valid).all(axis=1)]
    test = test[np.isfinite(test).all(axis=1)]
    bias = (train[:, :2] - train[:, 2:]).mean(axis=0)
    cov = np.cov(train[:, :2] - train[:, 2:], rowvar=False)
    weights, _ = minimum_variance_simplex(cov)
    delta = 3.0
    validation = valid[:, :2] - bias
    patterns = []
    for mask in ([0], [1], [0, 1]):
        prediction = validation[:, mask].mean(axis=1) if len(mask) == 1 else validation @ weights
        patterns.append(dict(
            features=[("pulse", "past_ecg")[i] for i in mask],
            covariance=cov[np.ix_(mask, mask)].tolist(),
            validation={"hits": int((np.abs(prediction - valid[:, 2]) <= delta).sum()), "trials": len(valid)},
        ))
    model = Calibration(
        schema_version=1, algorithm_version="baize-fusion-1", calibration_id="bidmc-replay-hr",
        validation_dataset="BIDMC records 23–33", target="current_resting_load", activity="rest",
        window_s=120, delta_task=delta, unit="bpm", conflict_cutoff=2.5, device_ids=["offline-replay"],
        features={
            "pulse": dict(chain="watch", metric="hr", slope=1, intercept=0, bias=bias[0], fresh_s=90),
            "past_ecg": dict(chain="context", metric="hr", slope=1, intercept=0, bias=bias[1], fresh_s=90),
        },
        patterns=patterns,
    )
    predictions = []
    for i, (pulse, past, target) in enumerate(test):
        candidates = []
        for name, value, lag in (("pulse", pulse, 0), ("past_ecg", past, 60)):
            fact = dict(measured_at=START - timedelta(seconds=lag), activity_state="rest",
                        origin="observed", value=value, source_event_id=f"{i}:{name}", id=f"{i}:{name}",
                        unit="bpm", device_id="offline-replay")
            candidates.append(estimate(name, model.features[name], fact, START, 120, continuous=True))
        out = fuse_target(model, candidates)
        if out["assessment"]:
            predictions.append((pulse - bias[0], past - bias[1], out["assessment"]["estimate"], target))
    accepted = np.asarray(predictions).reshape(-1, 4)
    labels = ("Pulse only", "Prior ECG only", "Dual-link fusion")
    return {
        "records": [22, 11, 20], "train_windows": len(train), "validation_windows": len(valid),
        "test_windows": len(test), "accepted": len(accepted), "weights": dict(zip(("pulse", "past_ecg"), weights.tolist())),
        "mae_bpm_common_windows": {name: float(np.mean(abs(accepted[:, i] - accepted[:, 3])))
                                   for i, name in enumerate(labels)},
        "within_3_bpm_common_windows": {name: float(np.mean(abs(accepted[:, i] - accepted[:, 3]) <= 3))
                                        for i, name in enumerate(labels)},
        "single_path_mae_all_windows": dict(zip(labels[:2], np.mean(abs(test[:, :2] - bias - test[:, 2:]),
                                                                   axis=0).tolist())),
        "conflict_abstention_rate": 1 - len(accepted) / len(test),
        "validation_within_3_bpm": {"+".join(p["features"]): p["validation"]["hits"] / len(valid) for p in patterns},
    }


def bars(path, title, caption, values, unit, upper=None):
    fig, ax = plt.subplots(figsize=(8.6, 3.9), layout="constrained")
    ax.set_title(title, loc="left", fontweight="bold", fontsize=14, pad=12)
    colors = ["#658191"] * (len(values) - 1) + ["#007e72"]
    series = ax.barh(list(values), list(values.values()), color=colors, height=0.55)
    ax.bar_label(series, fmt=f"%.2f{unit}", padding=4, fontsize=9)
    ax.invert_yaxis()
    ax.set_xlim(0, upper or 1.25 * max(values.values()))
    ax.set_xlabel(caption, loc="left")
    ax.grid(axis="x", alpha=0.2)
    ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.tick_params(axis="y", length=0)
    fig.savefig(path, dpi=170, facecolor="white")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache/innovation")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/algorithm-evaluation")
    parser.add_argument("--photos-per-class", type=int, default=30, choices=range(1, 1001), metavar="1..1000")
    parser.add_argument("--models-only", action="store_true")
    args = parser.parse_args()
    prepare_models(args.cache)
    if args.models_only:
        return
    args.out.mkdir(parents=True, exist_ok=True)
    photo = photo_eval(args.cache, args.photos_per_class)
    print("Photo", photo["ensemble_top1"], flush=True)
    mem = memory_eval(args.cache)
    bio = health_eval(args.cache)
    bars(args.out / "photo.png", "CIFAR-10 photo classification",
         f"Accuracy (%) | {photo['n']} test images, balanced sample",
         {"Chance": 10, "Single prompt": 100 * photo["single_prompt_top1"],
          "Prompt ensemble": 100 * photo["ensemble_top1"], "Ensemble Top-3": 100 * photo["ensemble_top3"]}, "%", 112)
    bars(args.out / "memory.png", "LoCoMo memory evidence retrieval",
         f"Mean Recall@3 (%) | {mem['answerable']} answerable questions",
         {key: value * 100 for key, value in mem["recall_at_3"].items()}, "%", 78)
    bars(args.out / "physio.png", "BIDMC dual-link heart rate replay",
         f"Mean absolute error (bpm) | {bio['accepted']} common test windows",
         bio["mae_bpm_common_windows"], " bpm")
    results = {"photo": photo, "memory": mem, "physio": bio}
    (args.out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps({"photo": {k: v for k, v in photo.items() if k != "source_rows"},
                      "memory": mem, "physio": bio}, indent=2))


if __name__ == "__main__":
    main()

