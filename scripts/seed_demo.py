"""幂等生成演示数据（A 侧联调交付用）。

创建：演示用户、设备 + 绑定、UserConfig、3 颗星、2 条提醒、若干动作卡。
按固定 phone / device_id / star title / reminder text / action code 查找或更新，
重复执行不会产生重复数据。

用法（先执行 alembic upgrade head）：
    python scripts/seed_demo.py
"""

import asyncio
import hashlib
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
# 统一在 backend 目录下解析相对 SQLite 路径与 .env
os.chdir(BACKEND)

from sqlalchemy import select  # noqa: E402

from app.core.security import create_access_token, hash_password  # noqa: E402
from app.infrastructure.database import AsyncSessionLocal  # noqa: E402
from app.models.base import (  # noqa: E402
    ActionCard,
    Device,
    Reminder,
    Star,
    User,
    UserConfig,
    UserDevice,
)

DEMO_PHONE = "13800000000"
DEMO_PASSWORD = "demo1234"
DEMO_NICKNAME = "演示用户"
DEMO_DEVICE_ID = "demo-desk-001"
DEMO_DEVICE_NAME = "演示桌搭"
DEMO_DEVICE_KEY = "demo-device-key-0001"  # 仅演示用，生产必须替换

DEMO_STARS = [
    {
        "title": "深夜加班后的疲惫",
        "summary": "连续加班后胸口发闷，想早点休息却停不下来。",
        "four_symbol": "xuanwu",
        "color": "xuanming",
        "emotion_type": "you",
        "scene_tag": "work",
        "tags": ["加班", "疲惫"],
        "is_favorite": True,
    },
    {
        "title": "周末与朋友的晚餐",
        "summary": "很久没见的朋友聚在一起，聊到深夜仍觉轻松。",
        "four_symbol": "zhuque",
        "color": "chiyan",
        "emotion_type": "xi",
        "scene_tag": "social",
        "tags": ["朋友", "放松"],
    },
    {
        "title": "晨跑时的灵感",
        "summary": "清晨沿河慢跑，忽然想通了一个卡住很久的问题。",
        "four_symbol": "qinglong",
        "color": "cangqing",
        "emotion_type": "nu",
        "scene_tag": "sport",
        "tags": ["晨跑", "灵感"],
    },
]

DEMO_REMINDERS = [
    {"type": "strong", "text": "该喝水啦，起身活动一下", "offset_hours": 2},
    {"type": "gentle", "text": "睡前泡脚提醒：放下手机，早点休息", "offset_hours": 24},
]

DEMO_ACTIONS = [
    {
        "code": "DEMO-WATER",
        "state_label": "疲惫",
        "timing": "随时",
        "duration": "1 分钟",
        "method": "小口喝一杯温水，缓慢深呼吸三次。",
        "category": "日常",
        "risk_level": "low",
    },
    {
        "code": "DEMO-BREATHE",
        "state_label": "焦虑",
        "timing": "感到紧绷时",
        "duration": "4 分钟",
        "method": "四七八呼吸：吸气 4 秒、屏息 7 秒、呼气 8 秒，循环四组。",
        "category": "放松",
        "risk_level": "low",
    },
    {
        "code": "DEMO-STRETCH",
        "state_label": "久坐",
        "timing": "每小时一次",
        "duration": "3 分钟",
        "method": "起身做肩颈环绕与扩胸伸展，动作缓慢。",
        "category": "活动",
        "risk_level": "low",
    },
]


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def seed() -> None:
    async with AsyncSessionLocal() as db:
        created = {"user": False, "device": False, "stars": 0, "reminders": 0, "actions": 0}

        user = await db.scalar(select(User).where(User.phone == DEMO_PHONE))
        if user is None:
            user = User(phone=DEMO_PHONE, password_hash=hash_password(DEMO_PASSWORD), nickname=DEMO_NICKNAME)
            db.add(user)
            await db.flush()
            created["user"] = True
        elif user.nickname != DEMO_NICKNAME:
            user.nickname = DEMO_NICKNAME

        device = await db.scalar(select(Device).where(Device.device_id == DEMO_DEVICE_ID))
        if device is None:
            device = Device(
                device_id=DEMO_DEVICE_ID,
                name=DEMO_DEVICE_NAME,
                firmware_version="demo-1.0.0",
                default_user_id=user.id,
            )
            db.add(device)
            await db.flush()
            created["device"] = True
        else:
            device.name = DEMO_DEVICE_NAME
            device.default_user_id = user.id
        # 演示设备固定密钥，保证脚本可重复执行后仍能连上
        device.device_key_hash = hash_secret(DEMO_DEVICE_KEY)

        binding = await db.scalar(
            select(UserDevice).where(
                UserDevice.user_id == user.id,
                UserDevice.device_id == device.id,
            )
        )
        if binding is None:
            db.add(UserDevice(user_id=user.id, device_id=device.id))

        config = await db.get(UserConfig, user.id)
        if config is None:
            config = UserConfig(user_id=user.id)
            db.add(config)
        config.personality_tone = "gentle"
        config.empathy_ratio = 70
        config.wake_word = "白泽"
        config.ignore_foods = ["香菜"]
        config.sensitive_topics = ["体重"]
        config.dnd_start = "23:00"
        config.dnd_end = "07:00"
        config.care_level = "medium"
        config.dark_avoid = True
        config.vision_privacy = True
        config.skin_id = "default"
        config.voice_id = "default"

        now = datetime.now(timezone.utc)
        for item in DEMO_STARS:
            star = await db.scalar(
                select(Star).where(Star.user_id == user.id, Star.title == item["title"])
            )
            if star is None:
                star = Star(
                    user_id=user.id,
                    title=item["title"],
                    summary=item["summary"],
                    four_symbol=item.get("four_symbol"),
                    color=item.get("color"),
                    emotion_type=item.get("emotion_type"),
                    scene_tag=item.get("scene_tag"),
                    tags=item.get("tags"),
                    source="demo",
                    star_time=now,
                    is_favorite=item.get("is_favorite", False),
                )
                db.add(star)
                created["stars"] += 1
            else:
                star.summary = item["summary"]
                star.four_symbol = item.get("four_symbol")
                star.color = item.get("color")
                star.emotion_type = item.get("emotion_type")
                star.scene_tag = item.get("scene_tag")
                star.tags = item.get("tags")

        for item in DEMO_REMINDERS:
            reminder = await db.scalar(
                select(Reminder).where(
                    Reminder.user_id == user.id,
                    Reminder.text == item["text"],
                )
            )
            if reminder is None:
                db.add(
                    Reminder(
                        user_id=user.id,
                        device_id=device.id,
                        type=item["type"],
                        trigger_time=now + timedelta(hours=item["offset_hours"]),
                        text=item["text"],
                        status="pending",
                    )
                )
                created["reminders"] += 1

        for item in DEMO_ACTIONS:
            card = await db.scalar(select(ActionCard).where(ActionCard.code == item["code"]))
            if card is None:
                card = ActionCard(code=item["code"], method=item["method"])
                db.add(card)
                created["actions"] += 1
            card.state_label = item.get("state_label")
            card.timing = item.get("timing")
            card.duration = item.get("duration")
            card.method = item["method"]
            card.category = item.get("category")
            card.risk_level = item.get("risk_level", "low")

        await db.commit()

        token = create_access_token(user.id)

        star_count = len(
            (
                await db.execute(select(Star.id).where(Star.user_id == user.id, Star.deleted_at.is_(None)))
            ).all()
        )
        reminder_count = len(
            (
                await db.execute(
                    select(Reminder.id).where(Reminder.user_id == user.id, Reminder.deleted_at.is_(None))
                )
            ).all()
        )
        action_count = len((await db.execute(select(ActionCard.id))).all())

    print("===== BaiZe 演示数据 =====")
    print(f"演示用户手机号：{DEMO_PHONE}")
    print(f"演示用户密码：{DEMO_PASSWORD}")
    print(f"JWT：{token}")
    print(f"硬件 device_id：{DEMO_DEVICE_ID}")
    print(f"设备级 device_key（仅演示）：{DEMO_DEVICE_KEY}")
    print(
        f"本次新建：user={created['user']} device={created['device']} "
        f"stars={created['stars']} reminders={created['reminders']} actions={created['actions']}"
    )
    print(f"当前总量：stars={star_count} reminders={reminder_count} action_cards={action_count}")
    print("重复执行不会产生重复用户 / 设备 / 星 / 提醒 / 动作卡。")
    print("----- 联调环境 -----")
    print("后端监听端口：8000（docker compose）或 uvicorn 默认 8000")
    print("HTTP 基础路径：http://localhost:8000/api/v1")
    print(
        "设备 WSS：ws://localhost:8000/api/v1/device/ws"
        f"?device_id={DEMO_DEVICE_ID}&device_key={DEMO_DEVICE_KEY}"
    )
    print("App WSS：ws://localhost:8000/api/v1/app/ws?token=<JWT>")
    print("生产环境需由 nginx/Caddy 等反向代理终止 TLS，对外使用 wss:// 与 https://。")


if __name__ == "__main__":
    asyncio.run(seed())
