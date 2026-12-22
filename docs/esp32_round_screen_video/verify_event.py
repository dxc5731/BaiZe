"""Read one demo event from BaiZe's development SQLite DB. No external packages."""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event", help="串口 event_id 的最后 8 位或完整 UUID")
    parser.add_argument("--db", type=Path, default=Path("app-android/.venv/baize-dev.db"))
    args = parser.parse_args()
    key = args.event.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?", key):
        parser.error("请输入 8 位十六进制后缀或完整 UUID")
    if not args.db.is_file():
        parser.error("找不到开发库。请在 BaiZe 根目录运行，或用 --db 指定数据库文件。")
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            """SELECT decision_id, route, status, transitions, popup_payload, duration_sec,
                      pre_hr_bpm, post_hr_bpm, hr_delta_bpm, feedback, weight_delta
               FROM intervention_events
               WHERE is_demo = 1 AND deleted_at IS NULL AND decision_id LIKE ? LIMIT 2""",
            ("%" + key,),
        ).fetchall()
    if not rows:
        parser.error("未查到该演示事件。请核对事件编号、数据库路径和是否已重灌。")
    if len(rows) > 1:
        parser.error("后缀重复，请改用完整 event_id")
    event = rows[0]
    print("演示数据  event_id =", event["decision_id"])
    print("route =", event["route"], "  status =", event["status"])
    popup = json.loads(event["popup_payload"] or "null")
    if popup:
        print(popup["title"], " ", popup["top_status_line"])
    accepted = None
    for step in json.loads(event["transitions"]):
        stamp = datetime.fromisoformat(step["at"])
        print(stamp.astimezone().isoformat(timespec="milliseconds"), step["to"], step.get("action", ""))
        if step["to"] == "accepted":
            accepted = stamp
        if step["to"] == "completed":
            if accepted:
                print(f"服务端接收间隔 = {(stamp - accepted).total_seconds():.2f} s")
            print("快进标记 =", step.get("demo_fast_forward", "未记录"))
    if event["status"] == "completed":
        print(f"上报时长 = {event['duration_sec']} s")
        print(f"模拟心率 = {event['pre_hr_bpm']:g} -> {event['post_hr_bpm']:g} bpm")
        print(f"hr_delta_bpm = {event['hr_delta_bpm']:+g}")
        print("feedback =", event["feedback"], "  weight_delta =", event["weight_delta"])


if __name__ == "__main__":
    main()
