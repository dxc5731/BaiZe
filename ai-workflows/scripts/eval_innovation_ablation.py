"""Run follow-up ablations on the public BaiZe benchmarks."""
from __future__ import annotations

import argparse
import json
import re
from datetime import timedelta
from pathlib import Path

import numpy as np

from eval_innovations import (
    ROOT, START, LOCOMO, MemoryEmbeddingService, MemoryItem, download, embeddings,
    memory_edges, retrieve_memory_timelines,
)

STRATEGIES = ("dense", "timeline", "two_seeds_then_graph", "neighbor_rerank")
SPLITS = ("dev", "test")


def read_dialogue(sample, model):
    conversation = sample["conversation"]
    sessions = sorted(
        (key for key in conversation if re.fullmatch(r"session_\d+", key)),
        key=lambda key: int(key.split("_")[1]),
    )
    turns = [turn for key in sessions for turn in conversation[key]]
    session_ids = [i for i, key in enumerate(sessions) for _ in conversation[key]]
    text = [f'{turn["speaker"]}: {turn["text"]}' for turn in turns]
    vectors = embeddings(model, text)
    nodes = [MemoryItem(id=turn["dia_id"], type="repeated_event", content=content,
                        importance=0.5, created_at=START + timedelta(minutes=i), embedding=vector)
             for i, (turn, content, vector) in enumerate(zip(turns, text, vectors, strict=True))]
    edges = memory_edges(np.asarray(vectors, dtype=np.float32), turns, session_ids)
    positions = {node.id: i for i, node in enumerate(nodes)}
    links = [(positions[e.src_memory_id], positions[e.dst_memory_id]) for e in edges]
    return nodes, edges, positions, session_ids, links


def recall(ids, gold):
    return len(gold.intersection(ids)) / len(gold)


def rank_variants(question, vector, nodes, edges, positions, links, k):
    result = retrieve_memory_timelines(question, nodes, edges, query_embedding=vector,
                                       top_k=k, max_timelines=k, sim_threshold=-1)
    seeds = [node.id for node in result.seed_nodes]
    expanded = []
    for line in result.timelines:
        members = {node.id for node in line.nodes}
        seed = next(s for s in seeds if s in members)
        expanded.append(seed)
        expanded.extend(node.id for node in reversed(line.nodes) if node.id != seed)
    ordered = list(dict.fromkeys(expanded + seeds))

    # Retrieval score plus a bounded bonus from one directly linked, higher-scoring node.
    query_scores = np.array([result.seed_scores[node.id] for node in nodes])
    neighbor_scores = query_scores.copy()
    for left, right in links:
        neighbor_scores[left] = max(neighbor_scores[left], query_scores[right])
        neighbor_scores[right] = max(neighbor_scores[right], query_scores[left])
    boosted = query_scores + 0.25 * (neighbor_scores - query_scores)
    shortlist = np.argsort(-boosted, kind="stable")[:k]
    return {
        "dense": seeds,
        "timeline": ordered[:k],
        "two_seeds_then_graph": list(dict.fromkeys(seeds[:2] + ordered))[:k],
        "neighbor_rerank": [nodes[i].id for i in shortlist],
    }


def memory_summary(rows, budget):
    groups = {"all": rows, "temporal": [r for r in rows if r["temporal"]],
              "cross_session": [r for r in rows if r["cross_session"]]}
    return {
        key: {"n": len(group), "recall": {
            method: float(np.mean([row["rank"][budget][method] for row in group]))
            for method in STRATEGIES}}
        for key, group in groups.items()
    }


def memory_eval(cache):
    data = json.loads(download(cache / "locomo10.json", LOCOMO).read_text(encoding="utf-8"))
    model = MemoryEmbeddingService(cache / "bge-en")
    records = {split: [] for split in SPLITS}
    gates = {split: {"answerable": [], "adversarial": [], "entity_swap": []} for split in SPLITS}
    split_ids = {split: [] for split in SPLITS}
    for i, sample in enumerate(sorted(data, key=lambda s: s["sample_id"])):
        split = SPLITS[i % 2]
        split_ids[split].append(sample["sample_id"])
        nodes, edges, positions, sessions, links = read_dialogue(sample, model)
        questions = sample["qa"]
        texts = [q["question"] for q in questions]
        speakers = [sample["conversation"][key] for key in ("speaker_a", "speaker_b")]
        name_pattern = re.compile(r"\b(?:" + "|".join(re.escape(name) for name in speakers) + r")\b",
                                  flags=re.IGNORECASE)
        swaps = [name_pattern.sub("Morgan Vale", text) for text in texts]
        stress = [swap for q, text, swap in zip(questions, texts, swaps, strict=True)
                  if q["category"] != 5 and swap != text and "morgan vale" not in text.casefold()]
        queries = embeddings(model, ["Represent this sentence for searching relevant passages: " + text
                                     for text in texts + stress])
        matrix = np.asarray([node.embedding for node in nodes], dtype=np.float32)
        highest = (np.asarray(queries, dtype=np.float32) @ matrix.T).max(axis=1)
        gates[split]["entity_swap"].extend(highest[len(texts):].tolist())
        for q, vector, score in zip(questions, queries[:len(texts)], highest[:len(texts)], strict=True):
            if q["category"] == 5:
                gates[split]["adversarial"].append(float(score))
                continue
            gold = set(q.get("evidence", [])) & positions.keys()
            if not gold:
                continue
            gates[split]["answerable"].append(float(score))
            ranked = {}
            for budget in (3, 5):
                variants = rank_variants(q["question"], vector, nodes, edges, positions, links, budget)
                assert all(len(set(ids)) == len(ids) <= budget for ids in variants.values())
                ranked[budget] = {key: recall(ids, gold) for key, ids in variants.items()}
            records[split].append({
                "temporal": q["category"] == 2,
                "cross_session": len({sessions[positions[node]] for node in gold}) > 1,
                "rank": ranked,
            })
        print("LoCoMo", split, sample["sample_id"], flush=True)

    def gate_metrics(split, threshold):
        return {kind: {"n": len(scores), "retrieval_rate": float(np.mean(np.asarray(scores) >= threshold))}
                for kind, scores in gates[split].items()}

    thresholds = [0.54, *np.round(np.arange(0.55, 0.901, 0.01), 2).tolist()]
    feasible = [t for t in thresholds if gate_metrics("dev", t)["answerable"]["retrieval_rate"] >= 0.90]
    selected = max(feasible) if feasible else 0.54
    return {
        "dialogue_ids": split_ids,
        "retrieval": {split: {k: memory_summary(records[split], k) for k in (3, 5)} for split in SPLITS},
        "gate": {"selected_threshold": selected, "dev_min_answerable_coverage": 0.90,
                 "default": {split: gate_metrics(split, 0.54) for split in SPLITS},
                 "selected": {split: gate_metrics(split, selected) for split in SPLITS},
                 "curve": {split: [{"threshold": t, **gate_metrics(split, t)} for t in thresholds]
                           for split in SPLITS}},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", choices=("memory", "photo", "physio"))
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache/innovation")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/algorithm-evaluation")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.module == "memory":
        from eval_innovations import prepare_models
        prepare_models(args.cache)
        result = memory_eval(args.cache)
    else:
        from eval_innovation_stress import photo_eval, physio_eval
        result = (photo_eval if args.module == "photo" else physio_eval)(args.cache, args.out)
    path = args.out / f"ablation_{args.module}.json"
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                    encoding="utf-8")
    if args.module == "memory":
        plot_memory(result, args.out)
    print(path)


def plot_memory(result, out):
    import matplotlib.pyplot as plt

    groups = (("all", "All questions"), ("temporal", "Temporal questions"),
              ("cross_session", "Cross-session evidence"))
    labels = ("Dense", "Timeline", "Two seeds + graph", "Neighbor rerank")
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.5), layout="constrained", sharey=True)
    for ax, k in zip(axes, (3, 5), strict=True):
        rows = result["retrieval"]["test"][k]
        offsets = np.arange(len(groups))
        for i, (name, label) in enumerate(zip(STRATEGIES, labels, strict=True)):
            ax.bar(offsets + (i - 1.5) * 0.19,
                   [100 * rows[g]["recall"][name] for g, _ in groups], 0.18, label=label,
                   color=("#506c85", "#a38a58", "#368c78", "#6559a3")[i])
        ax.set_xticks(offsets, [f"{label}\n(n={rows[g]['n']})" for g, label in groups], fontsize=8)
        ax.set_title(f"Recall@{k}")
        ax.grid(axis="y", alpha=0.25)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("Mean evidence recall (%)")
    axes[1].legend(frameon=False, fontsize=8, loc="upper right")
    fig.suptitle("LoCoMo evidence retrieval on five held-out dialogues", fontweight="bold")
    fig.savefig(out / "ablation_memory.png", dpi=170, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    main()

