"""认主底库样本读写模型。"""

from pydantic import BaseModel, field_validator

MAX_SAMPLE_URL_LENGTH = 255


def validate_sample_url(value: str | None) -> str | None:
    """仅接受 /static/ 开头或 http(s) URL，长度 <= 255；None 表示清空。"""
    if value is None:
        return None
    if len(value) > MAX_SAMPLE_URL_LENGTH:
        raise ValueError("样本 URL 长度不能超过 255")
    if not (
        value.startswith("/static/")
        or value.startswith("http://")
        or value.startswith("https://")
    ):
        raise ValueError("样本 URL 仅接受 /static/ 开头或 http(s) 地址")
    return value


class SampleUpdateRequest(BaseModel):
    face_image_url: str | None = None
    voiceprint_url: str | None = None

    @field_validator("face_image_url", "voiceprint_url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return validate_sample_url(value)


class SampleOut(BaseModel):
    face_image_url: str | None = None
    voiceprint_url: str | None = None


class RecognitionBaseEntry(BaseModel):
    user_id: str
    nickname: str | None = None
    is_primary: bool = False
    face_image_url: str | None = None
    voiceprint_url: str | None = None
    voice_clone_url: str | None = None
