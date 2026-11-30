import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from app.api.deps import get_current_user
from app.schemas.common import ApiResponse

router = APIRouter()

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
    kind: str
    filename: str
    original_name: str
    size: int
    url: str


@router.post("", response_model=ApiResponse[UploadResult])
async def upload_file(
    file: UploadFile = File(...),
    kind: str = Form(...),
    user=Depends(get_current_user),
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

    return ApiResponse(
        data=UploadResult(
            kind=kind,
            filename=stored_name,
            original_name=file.filename or stored_name,
            size=size,
            url=f"/static/{kind}/{stored_name}",
        )
    )
