from datetime import date

from pydantic import BaseModel


class FortuneOut(BaseModel):
    date: date
    sign_no: str
    sign_title: str
    sign_poem: str
    yi: str | None = None
    ji: str | None = None
    detail: str | None = None
    source: str
