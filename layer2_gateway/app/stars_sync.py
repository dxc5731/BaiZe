"""“腕上星晷”手表重力星盘：L3 真实星宿记忆 -> 板端 ``baize.stars_sync`` 轻量下发与六色示例星兜底。

规则（与 L1 ``application_demo.cc`` 严格对齐）：
1. 真实 L3 星辰优先（按 ``star_time`` 升序，最新凝星排在真实区末尾），最多 20 颗；
2. 真实星辰不足 14 颗时，自动补齐预设六色国风示例记忆星辰（``demo=true``）至 18 颗；
3. 星珠半径 5~7px 随记忆权重微差：收藏或 7 天内新凝星 = 7，30 天内 = 6，其余 = 5；
4. ``color`` 严格复用 CONTRACT 2.2 五志六色枚举，非法值归一为 ``wenyu``。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import time
from typing import Any

_TZ_CN = timezone(timedelta(hours=8))

_SOLAR_TERM_C21: tuple[tuple[str, float], ...] = (
    ("xiaohan", 5.4055),
    ("dahan", 20.12),
    ("lichun", 3.87),
    ("yushui", 18.73),
    ("jingzhe", 5.63),
    ("chunfen", 20.646),
    ("qingming", 4.81),
    ("guyu", 20.1),
    ("lixia", 5.52),
    ("xiaoman", 21.04),
    ("mangzhong", 5.678),
    ("xiazhi", 21.37),
    ("xiaoshu", 7.108),
    ("dashu", 22.83),
    ("liqiu", 7.5),
    ("chushu", 23.13),
    ("bailu", 7.646),
    ("qiufen", 23.042),
    ("hanlu", 8.318),
    ("shuangjiang", 23.438),
    ("lidong", 7.438),
    ("xiaoxue", 22.36),
    ("daxue", 7.18),
    ("dongzhi", 21.94),
)

STAR_COLORS = ("danzhu", "hupo", "shuangyue", "cangdai", "xuanming", "wenyu")
STAR_COLOR_CN = {
    "danzhu": "丹朱",
    "hupo": "琥珀",
    "shuangyue": "霜月",
    "cangdai": "苍黛",
    "xuanming": "玄冥",
    "wenyu": "温玉",
}
FOUR_SYMBOLS = ("qinglong", "zhuque", "baihu", "xuanwu")

MIN_REAL_BEFORE_FILL = 14
FILL_TARGET = 18
MAX_WATCH_STARS = 20

PRESET_DEMO_STARS: list[dict[str, Any]] = [
    {"color": "danzhu", "four_symbol": "qinglong", "star_host": "角", "title": "晨读一页得新知", "r": 6},
    {"color": "hupo", "four_symbol": "xuanwu", "star_host": "斗", "title": "深夜复盘思绪长", "r": 5},
    {"color": "shuangyue", "four_symbol": "xuanwu", "star_host": "虚", "title": "秋雨夜里的想念", "r": 6},
    {"color": "cangdai", "four_symbol": "qinglong", "star_host": "房", "title": "据理力争终释然", "r": 5},
    {"color": "xuanming", "four_symbol": "baihu", "star_host": "昴", "title": "答辩前夜定心丸", "r": 7},
    {"color": "wenyu", "four_symbol": "xuanwu", "star_host": "室", "title": "秋夜答辩终落定", "r": 7},
    {"color": "danzhu", "four_symbol": "zhuque", "star_host": "星", "title": "老友重逢共饮茶", "r": 7},
    {"color": "hupo", "four_symbol": "baihu", "star_host": "娄", "title": "慢下来想清楚的事", "r": 6},
    {"color": "shuangyue", "four_symbol": "baihu", "star_host": "毕", "title": "离家远行的不舍", "r": 5},
    {"color": "cangdai", "four_symbol": "baihu", "star_host": "参", "title": "被误解后的冷静", "r": 6},
    {"color": "xuanming", "four_symbol": "xuanwu", "star_host": "危", "title": "体检报告前忐忑", "r": 5},
    {"color": "wenyu", "four_symbol": "xuanwu", "star_host": "壁", "title": "陈皮暖饮贺收官", "r": 6},
    {"color": "danzhu", "four_symbol": "zhuque", "star_host": "翼", "title": "社团演出圆满谢幕", "r": 5},
    {"color": "hupo", "four_symbol": "zhuque", "star_host": "井", "title": "午后读书偶得", "r": 7},
    {"color": "shuangyue", "four_symbol": "xuanwu", "star_host": "女", "title": "一封未寄出的信", "r": 7},
    {"color": "cangdai", "four_symbol": "qinglong", "star_host": "氐", "title": "排队插曲一笑而过", "r": 7},
    {"color": "xuanming", "four_symbol": "qinglong", "star_host": "尾", "title": "第一次独自远行", "r": 6},
    {"color": "wenyu", "four_symbol": "qinglong", "star_host": "心", "title": "和家人视频的温暖", "r": 5},
]


def _parse_ts(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        s = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _clip_title(title: str, max_chars: int = 12) -> str:
    t = (title or "").strip().replace("\n", " ")
    return t[:max_chars] if len(t) > max_chars else t


def star_weight_radius(star: dict[str, Any], *, now_ts: float | None = None) -> int:
    now = time.time() if now_ts is None else now_ts
    if star.get("is_favorite"):
        return 7
    ts = _parse_ts(star.get("star_time") or star.get("created_at"))
    if ts is None:
        return 6
    age_days = (now - ts) / 86400.0
    if age_days <= 7:
        return 7
    if age_days <= 30:
        return 6
    return 5


def normalize_real_star(star: dict[str, Any], *, now_ts: float | None = None) -> dict[str, Any]:
    color = str(star.get("color") or "").strip().lower()
    if color not in STAR_COLORS:
        color = "wenyu"
    sym = str(star.get("four_symbol") or "").strip().lower()
    if sym not in FOUR_SYMBOLS:
        sym = "xuanwu"
    host = str(star.get("star_host") or "").strip().replace("宿", "")
    host = host[:1] if host else ""
    return {
        "id": str(star.get("id") or ""),
        "color": color,
        "four_symbol": sym,
        "star_host": host,
        "title": _clip_title(str(star.get("title") or "")),
        "r": star_weight_radius(star, now_ts=now_ts),
        "demo": False,
    }


def build_stars_sync_message(
    real_stars: list[dict[str, Any]] | None,
    *,
    source: str = "l3",
    now_ts: float | None = None,
) -> dict[str, Any]:
    real_sorted = sorted(
        list(real_stars or []),
        key=lambda s: _parse_ts(s.get("star_time") or s.get("created_at")) or 0.0,
    )
    if len(real_sorted) > MAX_WATCH_STARS:
        real_sorted = real_sorted[-MAX_WATCH_STARS:]  # keep the newest 20, still oldest -> newest
    stars = [normalize_real_star(s, now_ts=now_ts) for s in real_sorted]
    real_n = len(stars)
    demo_n = 0
    if real_n < MIN_REAL_BEFORE_FILL:
        titles = {s["title"] for s in stars}
        for p in PRESET_DEMO_STARS:
            if len(stars) >= FILL_TARGET:
                break
            if p["title"] in titles:
                continue
            stars.append({**p, "id": f"demo-{len(stars)}", "demo": True})
            demo_n += 1
    return {
        "type": "baize.stars_sync",
        "source": source,
        "real_count": real_n,
        "demo_count": demo_n,
        "total": len(stars),
        "stars": stars,
    }


def compute_solar_term_code(dt: datetime | None = None) -> str:
    """按东八区真实公历日期计算二十四节气标准拼音代码（21 世纪寿星天文历公式，与 L1/L3/Android 完全对齐）。"""
    if dt is None:
        target = datetime.now(_TZ_CN)
    elif dt.tzinfo is not None:
        target = dt.astimezone(_TZ_CN)
    else:
        target = dt
    year, month, day = target.year, target.month, target.day
    idx1 = (month - 1) * 2
    idx2 = idx1 + 1
    if 2001 <= year <= 2099:
        y = year % 100
        leap = (y - 1) // 4
        d1 = int(y * 0.2422 + _SOLAR_TERM_C21[idx1][1]) - leap
        d2 = int(y * 0.2422 + _SOLAR_TERM_C21[idx2][1]) - leap
    else:
        d1, d2 = 6, 21
    chosen = idx2 if day >= d2 else (idx1 if day >= d1 else (idx1 + 23) % 24)
    return _SOLAR_TERM_C21[chosen][0]


def build_time_sync_message(now_ts: float | None = None) -> dict[str, Any]:
    ts = time.time() if now_ts is None else now_ts
    local = datetime.fromtimestamp(ts).astimezone()
    off = local.utcoffset()
    offset_min = int(off.total_seconds() // 60) if off is not None else 480
    sign = "-" if offset_min >= 0 else "+"  # POSIX TZ sign is inverted (UTC+8 -> "CST-8")
    hh = abs(offset_min) // 60
    mm = abs(offset_min) % 60
    name = "CST" if offset_min == 480 else "LOC"
    tz = f"{name}{sign}{hh}" + (f":{mm:02d}" if mm else "")
    return {
        "type": "baize.time_sync",
        "epoch_ms": int(ts * 1000),
        "tz": tz,
        "tz_offset_min": offset_min,
        "iso": local.isoformat(timespec="seconds"),
        "solar_term": compute_solar_term_code(local),
    }
