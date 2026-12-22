"""五音伴眠遥控：内置曲目列表 + 设备侧 play/stop 下发 command.voice。

不新增模型、不做迁移；track_id 命中内置曲目表即合法，
audio_url 允许为 null（B 后续替换真实元数据）。
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Device, UserDevice
from app.schemas.audio import AudioTrackOut, DeviceAudioRequest, DeviceAudioResult
from app.schemas.common import ApiResponse
from app.services.device_gateway import device_gateway

router = APIRouter()

# 五音内置曲目：audio_url 为占位，部署时替换为可访问的真实音频文件 URL。
TRACKS: list[AudioTrackOut] = [
    AudioTrackOut(
        id="wu-jiao",
        name="角调·春山",
        element="角",
        description="木音，清越如春风过山",
        duration_seconds=300,
        audio_url="/static/audio/placeholder-jiao.mp3",
    ),
    AudioTrackOut(
        id="wu-zhi",
        name="徵调·夏日",
        element="徵",
        description="火音，热烈明快",
        duration_seconds=300,
        audio_url="/static/audio/placeholder-zhi.mp3",
    ),
    AudioTrackOut(
        id="wu-gong",
        name="宫调·静夜",
        element="宫",
        description="土音，沉稳安神",
        duration_seconds=300,
        audio_url="/static/audio/placeholder-gong.mp3",
    ),
    AudioTrackOut(
        id="wu-shang",
        name="商调·秋霜",
        element="商",
        description="金音，肃而不杀",
        duration_seconds=300,
        audio_url="/static/audio/placeholder-shang.mp3",
    ),
    AudioTrackOut(
        id="wu-yu",
        name="羽调·冬水",
        element="羽",
        description="水音，澄澈入寐",
        duration_seconds=300,
        audio_url="/static/audio/placeholder-yu.mp3",
    ),
]

TRACK_BY_ID: dict[str, AudioTrackOut] = {track.id: track for track in TRACKS}


async def _require_bound_device(device_id: str, user_id: str, db: AsyncSession) -> Device:
    device = await db.scalar(select(Device).where(Device.device_id == device_id))
    if device is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    bound = await db.scalar(
        select(UserDevice.id).where(
            UserDevice.user_id == user_id,
            UserDevice.device_id == device.id,
        )
    )
    if bound is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    return device


@router.get("/audio/tracks", response_model=ApiResponse[list[AudioTrackOut]])
async def list_tracks(_user=Depends(get_current_user)):
    return ApiResponse(data=TRACKS)


@router.post("/devices/{device_id}/audio", response_model=ApiResponse[DeviceAudioResult])
async def device_audio(
    device_id: str,
    payload: DeviceAudioRequest,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_bound_device(device_id, user.id, db)

    track = None
    if payload.action == "play":
        if not payload.track_id:
            raise HTTPException(status_code=400, detail="play 必须指定 track_id")
        track = TRACK_BY_ID.get(payload.track_id)
        if track is None and payload.track_id != "white-noise":
            raise HTTPException(status_code=400, detail="不支持的 track_id")

    audio_url = track.audio_url if track is not None else None
    voice_payload: dict[str, object] = {
        "action": payload.action,
        "track_id": payload.track_id,
        "volume": payload.volume,
        "audio_url": audio_url,
    }
    if payload.fade_minutes is not None:
        voice_payload["fade_minutes"] = payload.fade_minutes
    if payload.fade_seconds_override is not None:
        voice_payload["fade_seconds_override"] = payload.fade_seconds_override
    sent, command_id = await device_gateway.send_command_with_id(
        device_id, "command.voice", voice_payload
    )
    return ApiResponse(data=DeviceAudioResult(sent=sent, command_id=command_id))
