"""Run from the repository root with python scripts/health_simulator/replay_linche.py."""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ai-workflows" / "algorithm-collab"))


def main():
    from health_kernel.scenarios.linche_14d import replay

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    run = replay()
    daily = Counter(row.local_date for row in run.segments)
    print(
        f"[演示数据] 林澈 14 天，L0 {run.minutes} 分钟 -> L1 {len(run.segments)} 段，"
        f"每日 {min(daily.values())}-{max(daily.values())} 段，压缩率 {1 - len(run.segments) / run.minutes:.2%}"
    )
    for name, scene in run.scenes.items():
        decision = scene.evaluation.decision
        print(f"{name} HR {scene.hr:g} {decision.route.value}", decision.suppression_reason or "")
        if scene.outcome:
            out = scene.outcome
            print(
                f"晨间基线 HR {scene.baseline_hr:.1f}, RMSSD {scene.baseline_rmssd:.1f} ms。"
                f"呼吸后 {out.post_hr_bpm:g} bpm，变化 {-out.hr_delta_bpm:+g} bpm，hr_delta_bpm={out.hr_delta_bpm:+g}"
            )
        if name == "wed_1530_milktea":
            print(
                f"{scene.goal}，称重 {scene.body.measurement_count_14d} 次，{scene.body.delta_14d_kg:+g} kg，"
                f"{scene.body.slope_kg_per_week:+.2f} kg/周，{scene.body.trend}"
            )
        if name == "fri_0145_gaming":
            print(
                f"近3日平均睡眠 {scene.sleep.avg_sleep_3d_min / 60:.1f} 小时，滚动睡眠债 {scene.sleep.rolling_debt_min:.1f} 分钟"
            )
    print("周一 08:50 ESP32")
    print(
        run.scenes["mon_0850_meeting"].evaluation.decision.popup_payload.model_dump_json(indent=2)
    )


if __name__ == "__main__":
    main()
