"""ESP32 text display simulator. Credentials are read from the environment by default."""

import argparse
import asyncio
import json
import os
import sys
import time
from urllib.parse import urlencode

import httpx
import websockets


def render(payload):
    print("-" * 38)
    for key in ("top_status_line", "title", "primary_text", "scroll_detail_text"):
        print(payload[key])
    print("  ".join("[" + b["label"] + "]" for b in payload["buttons"]))
    print("-" * 38)


async def breathe(envelope, send):
    payload = envelope["popup_payload"]
    render(payload)
    guide = payload.get("breathing_guide")
    # Never write synthetic heart rates to a real user's measurements.
    if not envelope["is_demo"]:
        return
    if not guide:
        if any(button["action"] == "acknowledge" for button in payload["buttons"]):
            await send({"action": "acknowledge"})
        return
    await send({"action": "start_breathing"})
    start = time.monotonic()
    elapsed = 0
    for cycle in range(guide["cycles"]):
        for phase, key in zip(
            guide["phase_texts"], ("inhale_sec", "hold_sec", "exhale_sec"), strict=True
        ):
            for left in range(guide[key], 0, -1):
                print(
                    f"[演示数据] 第{cycle + 1}轮 {phase.split()[0]} {left}秒 HR {round(114 - 32 * elapsed / guide['duration_sec'])}"
                )
                elapsed += 1
                await asyncio.sleep(max(0, start + elapsed - time.monotonic()))
    await send(
        {
            "action": "breathing_completed",
            "feedback_result": "helpful",
            "duration_sec": elapsed,
            "pre_hr_bpm": 114,
            "post_hr_bpm": 82,
        }
    )


async def http_mode(base, headers, once):
    last = None
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=15) as client:
        while True:
            response = await client.get("interventions/esp32/poll",params={"is_demo":"true"})
            data = response.raise_for_status().json()["data"]
            if data and data["event_id"] != last:
                last = data["event_id"]

                async def send(action, event_id=last):
                    result = await client.post(f"interventions/{event_id}/action", json=action)
                    print(result.raise_for_status().json()["data"])

                await breathe(data, send)
                if once:
                    return
            await asyncio.sleep(1.2)


async def ws_mode(base, headers, device_id, once):
    url = base.replace("http", "ws", 1) + "device/ws?" + urlencode({"device_id": device_id,"is_demo":"true"})
    async with websockets.connect(url, additional_headers=headers) as socket:
        await socket.send(
            json.dumps({"type": "device.hello", "payload": {"firmware_version": "esp32-lab"}})
        )

        async def show(data):
            async def send(action):
                await socket.send(
                    json.dumps(
                        {
                            "type": "watch.popup_action",
                            "payload": {"event_id": data["event_id"], **action},
                        }
                    )
                )

            await breathe(data, send)

        task = None
        seen = set()
        try:
            async for raw in socket:
                msg = json.loads(raw)
                if msg.get("command_id"):
                    await socket.send(
                        json.dumps({"type": "command_ack", "command_id": msg["command_id"]})
                    )
                if msg["type"] == "command.watch_popup":
                    data = msg["payload"]
                    if data["event_id"] in seen:
                        continue
                    seen.add(data["event_id"])
                    if task and not task.done():
                        task.cancel()
                    task = asyncio.create_task(show(data))
                    if once and (
                        not data["is_demo"]
                        or not any(
                            button["action"] in {"acknowledge", "start_breathing"}
                            for button in data["popup_payload"]["buttons"]
                        )
                    ):
                        await task
                        return
                elif msg["type"] in ("watch.ack", "watch.error", "command.light"):
                    print(msg)
                    if once and (
                        msg.get("payload", {}).get("status") in {"completed", "dismissed"}
                        or msg["type"] == "watch.error"
                    ):
                        return
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--mode", choices=["ws", "http"], default="ws")
    parser.add_argument("--device-id", default=os.getenv("BAIZE_DEVICE_ID"))
    parser.add_argument("--device-key", default=os.getenv("BAIZE_DEVICE_KEY"))
    parser.add_argument("--token", default=os.getenv("BAIZE_TOKEN"))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    base = args.base_url.rstrip("/") + "/api/v1/"
    if args.mode == "http" and args.token:
        headers = {"Authorization": "Bearer " + args.token}
    elif args.device_id and args.device_key:
        headers = {"X-Device-Key": args.device_key, "X-Device-Id": args.device_id}
    else:
        parser.error("需要设备ID与绑定密钥，HTTP模式也支持BAIZE_TOKEN")
    if args.mode == "ws":
        asyncio.run(ws_mode(base, headers, args.device_id, args.once))
    else:
        asyncio.run(http_mode(base, headers, args.once))


if __name__ == "__main__":
    main()
