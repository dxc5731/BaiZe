"""Async Layer 3 Gateway SSE Client & Round 4 Speaker Identity Injection Interface."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import settings

logger = logging.getLogger("baize.l2.l3client")

_CN_TZ = timezone(timedelta(hours=8))

# 本地节气离线兜底白泽灵签库（16 支，与 L3 ai-workflows/seeds/knowledge/daily_fortunes_fallback.json 100% 同源）
LOCAL_OFFLINE_FORTUNE_SIGNS: tuple[dict[str, str], ...] = (
    {
        "sign_no": "01",
        "sign_title": "青云得路",
        "sign_poem": "青云得路玉堂春，万里东风一片新。",
        "yi": "启程谋事、舒展筋骨",
        "ji": "急躁争执、贪多求全",
        "detail": "今日神气清朗，适合把心里酝酿已久的小计划迈出第一步。先做最顺手的一件，留半盏温水的余地走得更稳。",
    },
    {
        "sign_no": "02",
        "sign_title": "静水流深",
        "sign_poem": "静水无波映碧空，深潭蓄力自生风。",
        "yi": "静心读书、午后小憩",
        "ji": "心浮气躁、熬夜透支",
        "detail": "看似平淡的一天其实最宜沉淀。把节奏放慢半拍、按时吃一顿温热饭菜，暗中蓄下的力气来日自有回响。",
    },
    {
        "sign_no": "03",
        "sign_title": "月满西楼",
        "sign_poem": "明月清辉照小窗，故人一语暖心房。",
        "yi": "问候亲友、散步吹风",
        "ji": "独自闷扛、深夜胡思",
        "detail": "今日适合把心事分一点给信任的人。哪怕只是发一句简单的问候，也能让绷紧的肩膀悄悄松下来。",
    },
    {
        "sign_no": "04",
        "sign_title": "竹报平安",
        "sign_poem": "疏竹摇风报晚安，闲庭慢饮一心宽。",
        "yi": "整理桌面、早点安眠",
        "ji": "久坐不动、贪凉生冷",
        "detail": "急事缓办，缓事安心。每坐满一小时起身伸展两分钟，晚间早些收起屏幕。",
    },
    {
        "sign_no": "05",
        "sign_title": "云开见月",
        "sign_poem": "云散长空月正明，前路从此不须惊。",
        "yi": "理清头绪、温和表达",
        "ji": "反复内耗、拖延纠结",
        "detail": "近来盘旋在心头的小结正慢慢松动。把能做的和暂时放下的分开，心里便敞亮许多。",
    },
    {
        "sign_no": "06",
        "sign_title": "松风明月",
        "sign_poem": "浮云散尽见星辰，温茶一盏养精神。",
        "yi": "晒背片刻、慢饮温水",
        "ji": "久视伤神、贪食生冷",
        "detail": "白泽提醒你今天多照顾一下眼睛与肩颈。手边常备温热白水，比猛灌冰饮更养神。",
    },
    {
        "sign_no": "07",
        "sign_title": "雨润新芽",
        "sign_poem": "细雨无声润嫩芽，从容静待满庭花。",
        "yi": "小步试行、耐心观察",
        "ji": "苛责自己、急于求成",
        "detail": "新开始的习惯就像刚冒头的嫩芽。今天只要做到六七分就值得夸自己一句，细水长流最养人。",
    },
    {
        "sign_no": "08",
        "sign_title": "风雪夜归",
        "sign_poem": "归途晚灯常相候，一碗热汤慰远舟。",
        "yi": "温水泡脚、清淡热食",
        "ji": "深夜赶工、受凉吹风",
        "detail": "若近来奔波有些疲累，今晚不妨早些收心。吃点温热软食，睡前温水泡泡脚，把疲惫安稳交给枕头。",
    },
    {
        "sign_no": "09",
        "sign_title": "兰亭微风",
        "sign_poem": "清风拂袖散余烦，缓息三回意自闲。",
        "yi": "慢深呼吸、听曲舒心",
        "ji": "憋闷生闷气、久盯屏幕",
        "detail": "遇到琐碎小事惹人心烦时，试着把呼气拉得比吸气长一点，思绪自然会清澈下来。",
    },
    {
        "sign_no": "10",
        "sign_title": "温玉生辉",
        "sign_poem": "温玉含光不炫明，身心调和百事宁。",
        "yi": "规律三餐、平和待己",
        "ji": "过度自责、饮食无常",
        "detail": "今日贵在一个和字。按时吃饭、按点合眼，便是极好的调养。",
    },
    {
        "sign_no": "11",
        "sign_title": "柳暗花明",
        "sign_poem": "山重水复莫轻叹，转过溪桥见暖春。",
        "yi": "换个视角、轻揉太冲",
        "ji": "钻牛角尖、熬夜刷屏",
        "detail": "卡住的时候不如先离开工位走几步换换空气，等心气顺了再回头看，往往会多出一条轻松的岔路。",
    },
    {
        "sign_no": "12",
        "sign_title": "晨露清欢",
        "sign_poem": "晨露微凉草木新，一朝清喜满衣襟。",
        "yi": "早起通风、记录小确幸",
        "ji": "赖床错过早餐、匆忙焦躁",
        "detail": "推开窗换一口新鲜空气，留意今天哪怕一件微小的好事，都值得收进心里发光。",
    },
    {
        "sign_no": "13",
        "sign_title": "秋水长天",
        "sign_poem": "秋水澄明映远天，心无挂碍自安然。",
        "yi": "远眺护眼、适度留白",
        "ji": "思虑过重、信息过载",
        "detail": "今天不妨给手机静音半小时，让视线落在远处的云影上，给思绪腾出一片空地。",
    },
    {
        "sign_no": "14",
        "sign_title": "梅香暗度",
        "sign_poem": "寒枝暗度一缕香，守得安宁岁月长。",
        "yi": "添衣保暖、早些收尾",
        "ji": "贪风受寒、勉强硬撑",
        "detail": "天寒露重时护好脖颈与脚踝最能留住元气。感觉累了就歇一歇，白泽一直在这儿替你守着。",
    },
    {
        "sign_no": "15",
        "sign_title": "琴韵安澜",
        "sign_poem": "徽音一曲抚波澜，夜色温柔好入眠。",
        "yi": "五音伴眠、轻揉神门",
        "ji": "睡前激辩、浓茶咖啡",
        "detail": "傍晚之后少碰浓茶咖啡，睡前放一段柔和五音，轻轻按揉手腕神门穴两分钟，愿你一夜好梦。",
    },
    {
        "sign_no": "16",
        "sign_title": "瑞泽常伴",
        "sign_poem": "星河万里照归人，岁岁平安暖似春。",
        "yi": "善待自己、随心小叙",
        "ji": "过度焦虑、忽略疲惫",
        "detail": "照顾好自己的心情与胃口就是头等大事。想倾诉或只想发会儿呆，随时都可以来找白泽聊聊。",
    },
)


def pick_local_fallback_fortune(
    seed_key: str,
    *,
    solar_term: str | None = None,
    date_str: str | None = None,
) -> dict[str, Any]:
    """当 L3 暂不可达或处于访客态时，从网关本地节气离线签库按日幂等返回一支灵签（确保摇签 100% 必出签）。"""
    today_cn = date_str or datetime.now(_CN_TZ).date().isoformat()
    digest = hashlib.sha256(f"{seed_key}:{today_cn}".encode("utf-8")).digest()
    idx = int.from_bytes(digest[:4], "big") % len(LOCAL_OFFLINE_FORTUNE_SIGNS)
    picked = dict(LOCAL_OFFLINE_FORTUNE_SIGNS[idx])
    picked["date"] = today_cn
    picked["source"] = "l2_offline_fallback"
    if solar_term:
        picked["solar_term"] = solar_term
    return picked


@dataclass
class SpeakerIdentity:
    """说话人身份结果（Round 3 默认使用 seed_local_dev 预置主人；Round 4 由声纹+人脸双模态认主动态产出）。"""

    user_id: str | None
    is_guest: bool = False
    confidence: float = 1.0
    source: str = "seed_local_dev"


class IdentityResolver:
    """说话人身份解析接口，预留 Round 4 3D-Speaker + InsightFace 无缝注入钩子。"""

    def __init__(self, default_user_id: str | None = None) -> None:
        self._default_user_id = default_user_id or settings.default_owner_user_id
        self._override: dict[str, SpeakerIdentity] = {}

    def set_device_override(
        self,
        device_id: str,
        *,
        user_id: str | None,
        is_guest: bool = False,
        source: str = "manual_override",
    ) -> SpeakerIdentity:
        ident = SpeakerIdentity(
            user_id=None if is_guest else user_id,
            is_guest=is_guest,
            confidence=1.0,
            source=source,
        )
        self._override[device_id] = ident
        return ident

    def clear_device_override(self, device_id: str) -> None:
        self._override.pop(device_id, None)

    def get_device_override(self, device_id: str) -> SpeakerIdentity | None:
        return self._override.get(device_id)

    async def resolve(
        self,
        device_id: str,
        *,
        turn_seq: int = 0,
        pcm16: Any = None,
        vision_frames: list[bytes] | None = None,
        vision_privacy: bool = True,
        spoken_duration_sec: float | None = None,
    ) -> SpeakerIdentity:
        if device_id in self._override:
            return self._override[device_id]
        from app.biometric_auth import biometric_engine

        t0_jpeg = vision_frames[0] if vision_frames else None
        fallback_jpegs = vision_frames[1:] if (vision_frames and len(vision_frames) > 1) else None
        return await biometric_engine.resolve_turn_identity(
            device_id,
            turn_seq=turn_seq,
            pcm16=pcm16,
            t0_jpeg=t0_jpeg,
            fallback_jpegs=fallback_jpegs,
            vision_privacy=vision_privacy,
            spoken_duration_sec=spoken_duration_sec,
        )


class Layer3ClientError(RuntimeError):
    pass


class Layer3Client:
    """消费 L3 ``/api/v1/gateway/sessions/chat`` SSE 流与 ``/close`` 会话归档的异步客户端。"""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        device_key: str | None = None,
        provision_key: str | None = None,
        credentials_path: Any = None,
        http_client: httpx.AsyncClient | None = None,
        ws_forward_hook: Callable[[str, str], Awaitable[bool]] | None = None,
    ) -> None:
        self.base_url = (base_url or settings.l3_base_url).rstrip("/")
        self.device_key = device_key or settings.l3_device_key
        self.provision_key = provision_key or settings.l3_provision_key
        self.credentials_path = credentials_path if credentials_path is not None else settings.credentials_file
        self._device_keys: dict[str, str] = {}
        self._external_client = http_client
        self._client: httpx.AsyncClient | None = http_client
        self.ws_forward_hook = ws_forward_hook
        self.load_persisted_credentials()

    def load_persisted_credentials(self) -> dict[str, str]:
        try:
            if self.credentials_path and self.credentials_path.is_file():
                raw = json.loads(self.credentials_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._device_keys = {
                        str(k): str(v)
                        for k, v in raw.items()
                        if isinstance(k, str) and isinstance(v, str) and v.strip()
                    }
        except Exception as exc:
            logger.warning("Load persisted device_credentials.json skipped: %s", exc)
        return dict(self._device_keys)

    def get_device_key(self, device_id: str) -> str:
        return self._device_keys.get(device_id) or self.device_key

    def save_persisted_credential(self, device_id: str, device_key: str | None) -> None:
        if device_key and device_key.strip():
            self._device_keys[device_id] = device_key.strip()
        else:
            self._device_keys.pop(device_id, None)
        try:
            if self.credentials_path:
                self.credentials_path.parent.mkdir(parents=True, exist_ok=True)
                self.credentials_path.write_text(
                    json.dumps(self._device_keys, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        except Exception as exc:
            logger.warning("Save persisted device_credentials.json skipped: %s", exc)

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = httpx.Timeout(
                timeout=settings.l3_stream_timeout_sec,
                connect=settings.l3_connect_timeout_sec,
            )
            self._client = httpx.AsyncClient(timeout=timeout)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._external_client is None:
            await self._client.aclose()
            self._client = None

    def _headers(self, device_id: str, *, sse: bool = False) -> dict[str, str]:
        hdrs = {
            "X-Device-Id": device_id,
            "X-Device-Key": self.get_device_key(device_id),
        }
        if sse:
            hdrs["Accept"] = "text/event-stream"
        return hdrs

    async def stream_chat(
        self,
        *,
        device_id: str,
        hardware_session_id: str,
        identity: SpeakerIdentity,
        text: str,
        trigger_source: str = "voice",
        multimodal: dict[str, Any] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        device_context: dict[str, Any] | None = None,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """增量解析并逐帧产出 L3 SSE ``(event_name, json_data)``，支持 task.cancel() <2ms 瞬断。"""
        url = f"{self.base_url}/api/v1/gateway/sessions/chat"
        payload: dict[str, Any] = {
            "device_id": device_id,
            "hardware_session_id": hardware_session_id,
            "user_id": None if identity.is_guest else identity.user_id,
            "is_guest": identity.is_guest,
            "trigger_source": trigger_source,
            "text": text,
            "multimodal": multimodal,
            "attachments": attachments,
            "device_context": device_context,
            "client_time": datetime.now(timezone.utc).astimezone().isoformat(),
        }

        client = self._get_client()
        async with client.stream(
            "POST",
            url,
            headers=self._headers(device_id, sse=True),
            json=payload,
        ) as resp:
            if resp.status_code != 200:
                body_bytes = await resp.aread()
                detail = body_bytes.decode("utf-8", errors="replace")[:300]
                raise Layer3ClientError(f"L3 SSE status={resp.status_code}: {detail}")

            event_name = "message"
            data_lines: list[str] = []
            async for raw_line in resp.aiter_lines():
                line = raw_line.rstrip("\r")
                if not line:
                    if data_lines:
                        joined = "\n".join(data_lines)
                        try:
                            parsed = json.loads(joined)
                        except json.JSONDecodeError:
                            parsed = {"raw": joined}
                        yield event_name, parsed
                    event_name = "message"
                    data_lines.clear()
                    continue

                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    event_name = line[len("event:") :].strip() or "message"
                elif line.startswith("data:"):
                    data_lines.append(line[len("data:") :].strip())

            if data_lines:
                joined = "\n".join(data_lines)
                try:
                    parsed = json.loads(joined)
                except json.JSONDecodeError:
                    parsed = {"raw": joined}
                yield event_name, parsed

    async def close_session(
        self,
        *,
        device_id: str,
        session_id: str | None = None,
        user_id: str | None = None,
        is_guest: bool = False,
        reason: str = "idle_timeout",
    ) -> dict[str, Any]:
        url = f"{self.base_url}/api/v1/gateway/sessions/close"
        payload = {
            "device_id": device_id,
            "session_id": session_id,
            "user_id": None if is_guest else user_id,
            "is_guest": is_guest,
            "reason": reason,
        }
        client = self._get_client()
        resp = await client.post(
            url,
            headers=self._headers(device_id, sse=False),
            json=payload,
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 close status={resp.status_code}: {resp.text[:240]}")
        body = resp.json()
        return body.get("data") or {}

    async def upload_attachment(
        self,
        *,
        device_id: str,
        file_bytes: bytes,
        filename: str,
        content_type: str,
        kind: str = "image",
        user_id: str | None = None,
        is_guest: bool = False,
        photo_role: str | None = None,
    ) -> str:
        """通过免 JWT 设备通道 ``POST /api/v1/uploads`` 上传代表帧/高清定格图/实景快照或声纹样本。"""
        url = f"{self.base_url}/api/v1/uploads"
        form_data: dict[str, str] = {
            "kind": kind,
            "is_guest": "true" if is_guest else "false",
        }
        if user_id and not is_guest:
            form_data["user_id"] = user_id
        if photo_role:
            form_data["photo_role"] = photo_role

        client = self._get_client()
        resp = await client.post(
            url,
            headers=self._headers(device_id, sse=False),
            data=form_data,
            files={"file": (filename, file_bytes, content_type)},
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 upload status={resp.status_code}: {resp.text[:240]}")
        data = (resp.json().get("data") or {})
        uploaded_url = str(data.get("url") or "").strip()
        if not uploaded_url:
            raise Layer3ClientError(f"L3 upload returned empty url: {resp.text[:200]}")
        return uploaded_url

    async def update_owner_samples(
        self,
        *,
        device_id: str,
        user_id: str | None = None,
        face_image_url: str | None = None,
        voiceprint_url: str | None = None,
    ) -> dict[str, Any]:
        """调用 ``PUT /api/v1/gateway/owner-samples`` 绑定默认主理人的正脸/声纹样本 URL。"""
        url = f"{self.base_url}/api/v1/gateway/owner-samples"
        payload: dict[str, Any] = {"device_id": device_id}
        if user_id:
            payload["user_id"] = user_id
        if face_image_url is not None:
            payload["face_image_url"] = face_image_url
        if voiceprint_url is not None:
            payload["voiceprint_url"] = voiceprint_url

        client = self._get_client()
        resp = await client.put(
            url,
            headers=self._headers(device_id, sse=False),
            json=payload,
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 owner-samples status={resp.status_code}: {resp.text[:240]}")
        return resp.json().get("data") or {}

    async def post_telemetry(
        self,
        *,
        device_id: str,
        payload: dict[str, Any],
        user_id: str | None = None,
        is_guest: bool = False,
    ) -> dict[str, Any]:
        """调用免 JWT ``POST /api/v1/gateway/telemetry`` 持久化探脉生理、微环境或呼吸对比记录。"""
        url = f"{self.base_url}/api/v1/gateway/telemetry"
        body: dict[str, Any] = dict(payload)
        body["device_id"] = device_id
        body["is_guest"] = bool(is_guest)
        if user_id and not is_guest:
            body.setdefault("user_id", user_id)

        client = self._get_client()
        resp = await client.post(
            url,
            headers=self._headers(device_id, sse=False),
            json=body,
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 telemetry status={resp.status_code}: {resp.text[:240]}")
        return resp.json().get("data") or {}

    async def get_today_fortune(
        self,
        *,
        device_id: str,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """调用免 JWT ``GET /api/v1/devices/{device_id}/fortune/today`` 获取与 App 同源同日锁定的每日白泽灵签。"""
        url = f"{self.base_url}/api/v1/devices/{device_id}/fortune/today"
        params: dict[str, str] = {}
        if user_id and user_id.strip():
            params["user_id"] = user_id.strip()

        client = self._get_client()
        resp = await client.get(
            url,
            headers=self._headers(device_id, sse=False),
            params=params or None,
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 fortune status={resp.status_code}: {resp.text[:240]}")
        return resp.json().get("data") or {}

    async def get_gateway_stars(
        self,
        *,
        device_id: str,
        user_id: str | None = None,
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        """调用免 JWT ``GET /api/v1/gateway/stars`` 拉取设备主人真实星宿记忆（供“腕上星晷”表盘 baize.stars_sync）。"""
        url = f"{self.base_url}/api/v1/gateway/stars"
        params: dict[str, Any] = {"limit": int(limit)}
        if user_id and user_id.strip():
            params["user_id"] = user_id.strip()
        client = self._get_client()
        resp = await client.get(url, headers=self._headers(device_id, sse=False), params=params)
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 gateway stars status={resp.status_code}: {resp.text[:240]}")
        data = resp.json().get("data") or {}
        items = data.get("items") if isinstance(data, dict) else data
        return list(items or [])

    async def forward_device_ws_sensor_event(
        self,
        *,
        device_id: str,
        sensor: str,
    ) -> bool:
        """将板端 ``poke`` / ``stroke`` 事件通过 L3 ``/api/v1/device/ws`` 实时转发至前台 Android App WS。"""
        if self.ws_forward_hook is not None:
            return await self.ws_forward_hook(device_id, sensor)

        try:
            import websockets
        except ImportError:
            logger.debug("websockets package not available; skipped device/ws forward for %s", sensor)
            return False

        ws_base = self.base_url.replace("https://", "wss://").replace("http://", "ws://")
        qs = urlencode({"device_id": device_id, "device_key": self.get_device_key(device_id)})
        ws_url = f"{ws_base}/api/v1/device/ws?{qs}"
        msg = json.dumps(
            {"type": "sensor.event", "payload": {"sensor": sensor, "valid": True}},
            ensure_ascii=False,
        )
        try:
            async with websockets.connect(
                ws_url,
                open_timeout=2.0,
                close_timeout=1.0,
            ) as ws:
                await ws.send(msg)
            return True
        except Exception as exc:
            logger.debug("[%s] Forward sensor.event (%s) to L3 /device/ws skipped: %s", device_id, sensor, exc)
            return False

    async def provision_device(
        self,
        *,
        device_id: str,
        claim_nonce: str,
        name: str | None = "灵兽白泽",
    ) -> dict[str, Any]:
        """调用 ``POST /api/v1/devices/provision`` 生成 6 位结契配对码并登记一次性 claim_nonce。"""
        url = f"{self.base_url}/api/v1/devices/provision"
        body: dict[str, Any] = {"device_id": device_id, "claim_nonce": claim_nonce}
        if name:
            body["name"] = name
        client = self._get_client()
        resp = await client.post(
            url,
            headers={"X-Provision-Key": self.provision_key},
            json=body,
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 provision status={resp.status_code}: {resp.text[:240]}")
        return resp.json().get("data") or {}

    async def claim_device_key(
        self,
        *,
        device_id: str,
        pair_code: str,
        claim_nonce: str,
    ) -> dict[str, Any]:
        """轮询 ``POST /api/v1/devices/claim-key`` 原子领回绑定后的 device_key。"""
        url = f"{self.base_url}/api/v1/devices/claim-key"
        client = self._get_client()
        resp = await client.post(
            url,
            headers={"X-Provision-Key": self.provision_key},
            json={
                "device_id": device_id,
                "pair_code": pair_code,
                "claim_nonce": claim_nonce,
            },
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 claim-key status={resp.status_code}: {resp.text[:240]}")
        return resp.json().get("data") or {}

    async def create_gateway_reminder(
        self,
        *,
        device_id: str,
        text: str,
        trigger_time_iso: str,
        reminder_type: str = "strong",
        user_id: str | None = None,
        related_session_id: str | None = None,
    ) -> dict[str, Any]:
        """调用免 JWT ``POST /api/v1/gateway/reminders`` 持久化口头约定定时提醒（防 LLM 偶发漏吐 [[CMD]]）。"""
        url = f"{self.base_url}/api/v1/gateway/reminders"
        body: dict[str, Any] = {
            "device_id": device_id,
            "type": reminder_type,
            "trigger_time": trigger_time_iso,
            "text": text,
        }
        if user_id:
            body["user_id"] = user_id
        if related_session_id:
            body["related_session_id"] = related_session_id
        client = self._get_client()
        resp = await client.post(
            url,
            headers=self._headers(device_id, sse=False),
            json=body,
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 gateway reminder status={resp.status_code}: {resp.text[:240]}")
        return resp.json().get("data") or {}

    async def update_gateway_user_config(
        self,
        *,
        device_id: str,
        user_id: str | None = None,
        is_guest: bool = False,
        voice_id: str | None = None,
        wake_word: str | None = None,
        vision_privacy: bool | None = None,
        skin_id: str | None = None,
    ) -> dict[str, Any]:
        """调用免 JWT ``PUT /api/v1/gateway/user-config`` 实时持久化口头换音色等用户偏好并同步通知 App。"""
        url = f"{self.base_url}/api/v1/gateway/user-config"
        body: dict[str, Any] = {
            "device_id": device_id,
            "is_guest": is_guest,
        }
        if user_id:
            body["user_id"] = user_id
        if voice_id is not None:
            body["voice_id"] = voice_id
        if wake_word is not None:
            body["wake_word"] = wake_word
        if vision_privacy is not None:
            body["vision_privacy"] = vision_privacy
        if skin_id is not None:
            body["skin_id"] = skin_id
        client = self._get_client()
        resp = await client.put(
            url,
            headers=self._headers(device_id, sse=False),
            json=body,
        )
        if resp.status_code != 200:
            raise Layer3ClientError(f"L3 gateway user-config status={resp.status_code}: {resp.text[:240]}")
        return resp.json().get("data") or {}


identity_resolver = IdentityResolver()
layer3_client = Layer3Client()
