"""6-Digit Pairing Code & Automatic Device-Key Claiming Proxy (Round 8 Task 2.2 / Contract Decision 5).

免除用户手动抄写 64 位十六进制密钥：
1. 默认保留 ``seed_local_dev.py`` 已绑定状态，支持日常免配对开箱即用；
2. 当收到板端 ``baize.pair_request``（如长按板载 ``KEY4`` 3 秒）或管理/测试触发 ``start_pairing`` 时：
   - L2 生成高熵一次性 ``claim_nonce``，调用 L3 ``POST /api/v1/devices/provision`` 获取 6 位 ``pair_code``；
   - 即刻向在线板端下发 ``baize.pair_code {pair_code, expires_in_sec}``，驱动 2.0 寸屏大字展示【瑞兽结契 · 6位配对码】；
   - 后台每 ``2s``（测试支持加速）轮询 L3 ``POST /api/v1/devices/claim-key``；
   - 一旦手机端点击 ``bind`` 成功：
     * 首次绑定（``status == "claimed"``）：原子领回 ``device_key`` 持久化至 ``.runtime/device_credentials.json``，并热重连 ``/api/v1/device/ws``；
     * 第 2 位+家庭成员追加绑定（``status == "bound_existing_key"``）：保持既有 ``device_key`` 不断联，自动刷新 1:N 认主底库；
   - 向板端下发 ``baize.pair_ok`` 写入 NVS 并收起配对页恢复主舞台。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import hashlib
import logging
import secrets
import time
from typing import Any

from app.layer3_client import Layer3Client, Layer3ClientError

logger = logging.getLogger("baize.l2.pairing")


class PairingManager:
    def __init__(
        self,
        *,
        l3_client: Layer3Client,
        get_device_conn: Callable[[str], Any],
        on_paired_callback: Callable[[str, str | None, str], Awaitable[None]],
    ) -> None:
        self._l3 = l3_client
        self._get_device_conn = get_device_conn
        self._on_paired_callback = on_paired_callback
        self._poll_tasks: dict[str, asyncio.Task[None]] = {}
        self._sessions: dict[str, dict[str, Any]] = {}

    def get_status(self, device_id: str) -> dict[str, Any] | None:
        info = self._sessions.get(device_id)
        return dict(info) if info is not None else None

    async def stop_all(self) -> None:
        for task in list(self._poll_tasks.values()):
            if not task.done():
                task.cancel()
        self._poll_tasks.clear()

    async def start_pairing(
        self,
        device_id: str,
        *,
        name: str = "灵兽白泽",
        poll_interval_sec: float = 2.0,
        timeout_sec: float = 600.0,
    ) -> dict[str, Any]:
        prev_task = self._poll_tasks.pop(device_id, None)
        if prev_task is not None and not prev_task.done():
            prev_task.cancel()

        claim_nonce = secrets.token_hex(16)
        prov = await self._l3.provision_device(
            device_id=device_id,
            claim_nonce=claim_nonce,
            name=name,
        )
        pair_code = str(prov.get("pair_code") or "").strip()
        if len(pair_code) != 6:
            raise Layer3ClientError(f"Invalid pair_code returned from L3: {prov}")

        session_state: dict[str, Any] = {
            "device_id": device_id,
            "pair_code": pair_code,
            "claim_nonce": claim_nonce,
            "status": "waiting_bind",
            "bound": False,
            "started_at": time.time(),
            "expires_at": prov.get("expires_at"),
            "key_fp": None,
        }
        self._sessions[device_id] = session_state

        conn = self._get_device_conn(device_id)
        if conn is not None:
            await conn.send_json_safe(
                {
                    "type": "baize.pair_code",
                    "pair_code": pair_code,
                    "expires_in_sec": int(timeout_sec),
                }
            )

        logger.info("[%s] Started 6-digit pairing session: pair_code=%s", device_id, pair_code)
        self._poll_tasks[device_id] = asyncio.create_task(
            self._poll_claim_loop(
                device_id=device_id,
                pair_code=pair_code,
                claim_nonce=claim_nonce,
                poll_interval_sec=max(0.2, poll_interval_sec),
                timeout_sec=max(5.0, timeout_sec),
            )
        )
        return {
            "device_id": device_id,
            "pair_code": pair_code,
            "expires_at": prov.get("expires_at"),
            "status": "waiting_bind",
        }

    async def _poll_claim_loop(
        self,
        *,
        device_id: str,
        pair_code: str,
        claim_nonce: str,
        poll_interval_sec: float,
        timeout_sec: float,
    ) -> None:
        deadline = time.monotonic() + timeout_sec
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(poll_interval_sec)
                try:
                    res = await self._l3.claim_device_key(
                        device_id=device_id,
                        pair_code=pair_code,
                        claim_nonce=claim_nonce,
                    )
                except Layer3ClientError as exc:
                    msg = str(exc)
                    if "status=404" in msg or "status=400" in msg:
                        logger.warning("[%s] Pairing session expired/closed: %s", device_id, msg)
                        if device_id in self._sessions:
                            self._sessions[device_id]["status"] = "expired"
                        return
                    logger.warning("[%s] Transient claim-key poll error: %s", device_id, exc)
                    continue

                if not res.get("bound"):
                    continue

                claimed_key = res.get("device_key")
                claim_status = str(res.get("status") or "claimed")
                if isinstance(claimed_key, str) and claimed_key.strip():
                    self._l3.save_persisted_credential(device_id, claimed_key.strip())

                effective_key = self._l3.get_device_key(device_id)
                key_fp = hashlib.sha256(effective_key.encode("utf-8")).hexdigest()[:12]

                if device_id in self._sessions:
                    self._sessions[device_id].update(
                        {
                            "status": claim_status,
                            "bound": True,
                            "key_fp": key_fp,
                            "completed_at": time.time(),
                        }
                    )

                conn = self._get_device_conn(device_id)
                if conn is not None:
                    await conn.send_json_safe(
                        {
                            "type": "baize.pair_ok",
                            "device_id": device_id,
                            "paired": True,
                            "status": claim_status,
                            "key_fp": key_fp,
                        }
                    )

                await self._on_paired_callback(
                    device_id,
                    claimed_key if isinstance(claimed_key, str) else None,
                    claim_status,
                )
                logger.info(
                    "[%s] Pairing completed! status=%s new_key=%s key_fp=%s",
                    device_id,
                    claim_status,
                    bool(claimed_key),
                    key_fp,
                )
                return

            if device_id in self._sessions:
                self._sessions[device_id]["status"] = "timeout"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("[%s] Pairing poll unexpected error: %s", device_id, exc)
        finally:
            if self._poll_tasks.get(device_id) is asyncio.current_task():
                self._poll_tasks.pop(device_id, None)
