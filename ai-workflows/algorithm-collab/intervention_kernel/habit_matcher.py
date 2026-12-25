import re
from collections.abc import Iterable
from datetime import datetime, time, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field
from shared.health_models import LOCAL


class HabitSlot(BaseModel):
    memory_id: str
    weekdays: set[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1)  # Monday = 0
    start: time
    kind: Literal["exercise", "pressure"]
    topic: str = Field(pattern=r"^[一-鿿A-Za-z0-9]{1,5}$")
    duration_min: int = Field(default=30, gt=0, le=1440)

    def matches(self, now: datetime) -> bool:
        local = now.astimezone(LOCAL)
        lead = timedelta(minutes=20 if self.kind == "pressure" else 0)
        for offset in (-1, 0, 1):
            day = local.date() + timedelta(days=offset)
            start = datetime.combine(day, self.start, LOCAL)
            if day.weekday() in self.weekdays and start - lead <= local <= start + timedelta(
                minutes=self.duration_min
            ):
                return True
        return False


_HOURS = {word: n for n, word in enumerate("零一二三四五六七八九十")}
_HOURS.update({"十一": 11, "十二": 12, "两": 2})
_CLOCK = re.compile(
    r"(凌晨|早上?|上午|下午|晚上?|傍晚|中午)?\s*(\d{1,2}|十一|十二|[零一二两三四五六七八九十])(?:[:：](\d{1,2})|点(半|\d{1,2})?)"
)


def parse_habit(memory_id: str, content: str) -> HabitSlot | None:
    week = re.search(r"(?:周|星期|礼拜)([一二三四五六日天、，,和及]+)", content)
    clock = _CLOCK.search(content)
    exercise = re.search("慢跑|跑步|健身|运动|游泳|骑行|打球", content)
    topic = exercise or re.search("组会|汇报|答辩|例会|考试|面试|演讲", content)
    if not (week and clock and topic):
        return None
    days = {"一二三四五六日".index(d) for d in week[1].replace("天", "日") if d in "一二三四五六日"}
    period, number, minutes, after = clock.groups()
    hour = int(number) if number.isdigit() else _HOURS[number]
    minute = 30 if after == "半" else int(minutes or after or 0)
    if hour < 12 and period in ("下午", "晚上", "晚", "傍晚", "中午"):
        hour += 12
    if hour == 12 and period == "凌晨":
        hour = 0
    if hour >= 24 or minute >= 60 or not days:
        return None
    return HabitSlot(
        memory_id=memory_id,
        weekdays=days,
        start=time(hour, minute),
        topic=topic.group(),
        kind="exercise" if exercise else "pressure",
    )


class Preparation(BaseModel):
    evidence_id: str = Field(min_length=1)
    ts: AwareDatetime
    text: str
    source: Literal["star", "note", "goal"]


def retrieve_competence_evidences(
    topic: str, now: datetime, records: Iterable[Preparation]
) -> list[tuple[str, str]]:
    """Input is the user's active star, note and goal records. Quote completed clauses only."""
    keywords = [topic]
    if topic in ("组会", "汇报", "答辩", "例会", "演讲"):
        keywords += ["论文", "师兄", "PPT", "思路", "汇报", "组会", "幻灯片"]
    found = {}
    for record in sorted(records, key=lambda r: r.ts, reverse=True):
        if not now - timedelta(days=7) <= record.ts <= now:
            continue
        for clause in re.split("[，。！？；,;]", record.text):
            if not any(word.lower() in clause.lower() for word in keywords):
                continue
            if re.search(
                "没|未|计划|打算|准备要|争取|希望|明天|还要|想要|需要|能否|如果|目标是|尽量", clause
            ):
                continue
            if not re.search(
                "读完|完成|做完|对过|核对了|核对过|练过|整理好|写完|改好|排练了|精读了", clause
            ):
                continue
            phrase = re.sub("[^一-鿿a-zA-Z0-9]", "", clause)
            if 0 < len(phrase) <= 18 and phrase not in found.values():
                found.setdefault(record.evidence_id, phrase)
                break
    return list(found.items())
