"""桌搭设备模拟器（P0-4 自测）。

支持三种连接方式：
1. 已持有设备级密钥：``--device-key <key>`` 直接连接。
2. 自动配对：不传 ``--device-key`` 时，脚本会调用
   ``POST /api/v1/devices/provision`` 拿配对码 -> 调用 ``POST /api/v1/devices/bind``
   换取设备级 device_key（仅本次返回）-> 用该 key 连接。
3. 已有 App 登录态：额外传 ``--token``，配对时复用该用户。

用法（先启动后端，推荐先执行 alembic upgrade head）：
    python scripts/mock_desk_device.py --device-id mock-desk-001
    python scripts/mock_desk_device.py --device-id mock-desk-001 --device-key <64位key>
    python scripts/mock_desk_device.py --api-base http://127.0.0.1:8000 \
        --device-id mock-desk-002 --name "桌搭模拟器" --text "今天有点累"

脚本会发送 device.hello、sensor.event、transcription.text，并对所有
command.display / command.voice / command.light 回 command_ack。
"""

import argparse
import asyncio
import json
import sys
import time
from urllib.parse import quote

import httpx
import websockets

COMMAND_TYPES = {"command.display", "command.voice", "command.light"}


def _log(message: str) -> None:
    print(message, flush=True)


def resolve_device_key(args: argparse.Namespace) -> str:
    """未显式提供 device_key 时，走 provision -> bind 换取设备级密钥。"""
    if args.device_key:
        return args.device_key

    api_base = args.api_base.rstrip("/")
    _log(f"[*] provision: {api_base}/api/v1/devices/provision device_id={args.device_id}")
    with httpx.Client(base_url=api_base, timeout=10.0) as client:
        resp = client.post(
            "/api/v1/devices/provision",
            json={"device_id": args.device_id, "name": args.name},
            headers={"X-Provision-Key": args.provision_key},
        )
        resp.raise_for_status()
        provision = resp.json()["data"]
        pair_code = provision["pair_code"]
        _log(f"[*] 配对码已获取（有效期至 {provision['expires_at']}）")

        token = args.token
        if not token:
            phone = args.phone or f"138{int(time.time() * 1000) % 100000000:08d}"
            password = args.password
            resp = client.post("/api/v1/auth/register", json={"phone": phone, "password": password})
            if resp.status_code == 409:
                resp = client.post("/api/v1/auth/login", json={"phone": phone, "password": password})
            resp.raise_for_status()
            token = resp.json()["data"]["token"]
            _log(f"[*] 已使用临时 App 用户 {phone} 登录")

        resp = client.post(
            "/api/v1/devices/bind",
            json={"device_id": args.device_id, "pair_code": pair_code, "name": args.name},
            headers={"Authorization": f"Bearer {token}"},
        )
        resp.raise_for_status()
        result = resp.json()["data"]
        device_key = result.get("device_key")
        if result.get("already_bound") or not device_key:
            raise SystemExit(
                "[!] 设备已绑定且本次未返回新的 device_key；"
                "请改用 --device-key 传入已保存的密钥，或换一个 --device-id。"
            )
        _log(f"[*] 绑定成功，已获取设备级 device_key（仅本次返回，长度 {len(device_key)}）")
        return device_key


async def run(args: argparse.Namespace, device_key: str) -> int:
    url = f"{args.url}?device_id={quote(args.device_id)}&device_key={quote(device_key)}"
    command_count = 0

    _log(f"[*] connecting {args.url} (device_id={args.device_id})")
    try:
        async with websockets.connect(url) as ws:
            await ws.send(
                json.dumps(
                    {"type": "device.hello", "payload": {"firmware_version": args.firmware}},
                    ensure_ascii=False,
                )
            )
            await ws.send(
                json.dumps(
                    {
                        "type": "sensor.event",
                        "payload": {"sensor": "light", "value": 320, "unit": "lux", "valid": True},
                    },
                    ensure_ascii=False,
                )
            )
            await ws.send(
                json.dumps(
                    {"type": "transcription.text", "payload": {"text": args.text}},
                    ensure_ascii=False,
                )
            )
            _log("[*] connected")

            async def receive_loop() -> None:
                nonlocal command_count
                async for raw in ws:
                    message = json.loads(raw)
                    _log(f"[<-] {json.dumps(message, ensure_ascii=False)}")
                    if message.get("type") in COMMAND_TYPES:
                        command_count += 1
                        command_id = message.get("command_id")
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "command_ack",
                                    "command_id": command_id,
                                    "payload": {"command_id": command_id, "status": "delivered"},
                                },
                                ensure_ascii=False,
                            )
                        )
                        _log(f"[->] command_ack {command_id}")

            try:
                await asyncio.wait_for(receive_loop(), timeout=args.duration)
            except asyncio.TimeoutError:
                _log("[*] duration reached, closing")
            except websockets.ConnectionClosed:
                _log("[!] connection closed by server")
    except websockets.InvalidStatus as exc:
        _log(f"[!] 握手被拒绝：{exc}")
        return 1
    except websockets.ConnectionClosed as exc:
        _log(f"[!] 连接被关闭：{exc}")
        return 1
    except OSError as exc:
        _log(f"[!] 无法连接后端：{exc}")
        return 1

    _log(f"[*] received commands: {command_count}")
    return 0 if command_count > 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="BaiZe 桌搭设备模拟器")
    parser.add_argument("--api-base", default="http://127.0.0.1:8000", help="后端 REST 根地址")
    parser.add_argument("--url", default="ws://127.0.0.1:8000/api/v1/device/ws")
    parser.add_argument("--device-id", default="mock-desk-001")
    parser.add_argument("--device-key", default=None, help="设备级密钥；不传则自动 provision + bind")
    parser.add_argument("--provision-key", default="dev-provision-key-change-me")
    parser.add_argument("--token", default=None, help="App JWT；不传则自动注册临时用户")
    parser.add_argument("--phone", default=None)
    parser.add_argument("--password", default="pass1234")
    parser.add_argument("--name", default=None)
    parser.add_argument("--firmware", default="mock-0.1.0")
    parser.add_argument("--text", default="今天答辩结束了，有点累")
    parser.add_argument("--duration", type=float, default=8.0)
    args = parser.parse_args()

    try:
        device_key = resolve_device_key(args)
    except httpx.HTTPStatusError as exc:
        _log(f"[!] provision/bind 失败：{exc.response.status_code} {exc.response.text}")
        return 1
    except httpx.HTTPError as exc:
        _log(f"[!] 请求后端失败：{exc}")
        return 1

    return asyncio.run(run(args, device_key))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        _log("\n[*] interrupted")
