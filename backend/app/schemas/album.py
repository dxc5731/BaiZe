from datetime import datetime

from pydantic import BaseModel, ConfigDict


class AlbumPhotoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    url: str
    day: str
    created_at: datetime
    source: str = "桌搭归档"
    photo_role: str = "turn_context"
    caption: str = ""
    star_id: str | None = None
    star_title: str | None = None
    session_id: str | None = None
