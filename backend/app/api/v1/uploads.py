"""附件上传与受控访问。

- 上传：``POST /uploads``，落文件并记录 ``uploaded_files`` 归属。
- 访问：``GET /static/{kind}/{filename}``，仅附件所有者本人或其绑定设备可读；
  其他账号返回 403，未携带凭证返回 404（不暴露附件是否存在）。
- 设备侧凭证：``X-Device-Id`` + ``X-Device-Key`` 头，或同名 query 参数；
  用于 ``GET /devices/{id}/recognition-base`` 返回的样本 URL。
"""

import hashlib
import hmac
import mimetypes
import os
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.security import decode_access_token
from app.models.base import Device, UploadedFile, User, UserDevice
from app.schemas.common import ApiResponse

router = APIRouter()
static_router = APIRouter()

# backend/uploads/{kind}/{filename}
UPLOAD_ROOT = Path(__file__).resolve().parents[3] / "uploads"
UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)

MAX_UPLOAD_BYTES = 20 * 1024 * 1024

ALLOWED_EXTENSIONS: dict[str, set[str]] = {
    "image": {".jpg", ".jpeg", ".png", ".webp", ".gif"},
    "voice": {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".webm"},
    "report": {".pdf", ".png", ".jpg", ".jpeg"},
}


class UploadResult(BaseModel):
    id: str
    kind: str
    filename: str
    original_name: str
    size: int
    url: str


def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _device_key_matches(device: Device, device_key: str) -> bool:
    """设备级密钥优先；未配置时回退 DEVICE_SERVICE_KEY（仅本地开发）。"""
    if device.device_key_hash:
        return hmac.compare_digest(_hash_secret(device_key), device.device_key_hash)
    expected = os.getenv("DEVICE_SERVICE_KEY", "dev-device-key-change-me")
    return bool(expected) and hmac.compare_digest(device_key, expected)


def _token_from_request(request: Request) -> str | None:
    token = request.query_params.get("token")
    if token:
        return token.strip()
    authorization = request.headers.get("authorization") or ""
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


async def _user_from_request(request: Request, db: AsyncSession) -> User | None:
    token = _token_from_request(request)
    if not token:
        return None
    try:
        payload = decode_access_token(token)
    except Exception:
        return None
    user_id = payload.get("sub")
    if not user_id:
        return None
    user = await db.get(User, str(user_id))
    if user is None or user.deleted_at is not None:
        return None
    return user


def _device_credentials(request: Request) -> tuple[str | None, str | None]:
    device_id = request.query_params.get("device_id") or request.headers.get("x-device-id")
    device_key = request.query_params.get("device_key") or request.headers.get("x-device-key")
    return (device_id or None, device_key or None)


def _file_response(record: UploadedFile) -> FileResponse:
    path = UPLOAD_ROOT / record.kind / record.filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="附件不存在")
    media_type = record.content_type or mimetypes.guess_type(path.name)[0]
    return FileResponse(path, media_type=media_type)


@router.post("", response_model=ApiResponse[UploadResult])
async def upload_file(
    file: UploadFile = File(...),
    kind: str = Form(...),
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if kind not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="kind 仅支持 image / voice / report")

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS[kind]:
        raise HTTPException(status_code=400, detail=f"{kind} 不支持的文件类型：{suffix or '未知'}")

    target_dir = UPLOAD_ROOT / kind
    target_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    target_path = target_dir / stored_name

    size = 0
    try:
        with target_path.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="文件超过 20MB 限制")
                out.write(chunk)
    except HTTPException:
        target_path.unlink(missing_ok=True)
        raise
    except OSError:
        target_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="文件保存失败")

    if size == 0:
        target_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="文件为空")

    url = f"/static/{kind}/{stored_name}"
    record = UploadedFile(
        user_id=user.id,
        kind=kind,
        filename=stored_name,
        original_name=(file.filename or stored_name)[:255],
        size=size,
        content_type=file.content_type,
        url=url,
    )
    db.add(record)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        target_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="附件元数据保存失败")

    return ApiResponse(
        data=UploadResult(
            id=record.id,
            kind=kind,
            filename=stored_name,
            original_name=file.filename or stored_name,
            size=size,
            url=url,
        )
    )


@static_router.get("/{kind}/{filename}")
async def serve_upload_file(
    kind: str,
    filename: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """受控附件访问：所有者本人或其绑定设备可读。"""
    if kind not in ALLOWED_EXTENSIONS or Path(filename).name != filename:
        raise HTTPException(status_code=404, detail="附件不存在")

    record = await db.scalar(
        select(UploadedFile).where(
            UploadedFile.kind == kind,
            UploadedFile.filename == filename,
            UploadedFile.deleted_at.is_(None),
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="附件不存在")

    user = await _user_from_request(request, db)
    if user is not None and user.id == record.user_id:
        return _file_response(record)

    device_id, device_key = _device_credentials(request)
    if device_id and device_key:
        device = await db.scalar(select(Device).where(Device.device_id == device_id))
        if device is not None and device.deleted_at is None and _device_key_matches(device, device_key):
            bound = await db.scalar(
                select(UserDevice.id).where(
                    UserDevice.user_id == record.user_id,
                    UserDevice.device_id == device.id,
                )
            )
            if bound is not None:
                return _file_response(record)

    if user is not None or (device_id and device_key):
        raise HTTPException(status_code=403, detail="无权访问该附件")
    raise HTTPException(status_code=404, detail="附件不存在")
