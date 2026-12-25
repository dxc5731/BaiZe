"""Round 7 Deterministic Acupoint Guidance Card & Five-Tone (Wuyin) Sleep Music Normalization / Oral Fallback."""

from __future__ import annotations

import re
from typing import Any

# 标准中医保健穴位种子库（对齐 L3 ai-workflows/seeds/actions/tcm_action_cards.json 真实编码 + 常见口语推荐穴位）
ACUPOINT_CARDS: dict[str, dict[str, Any]] = {
    "AC-ACU-SHENMEN": {
        "code": "AC-ACU-SHENMEN",
        "name": "神门穴",
        "aliases": ("神门穴", "按揉神门", "轻揉神门", "点按神门", "神门"),
        "location_tip": "仰掌，在腕掌侧远端横纹小指侧端（尺侧腕屈肌腱桡侧凹陷处）找到神门穴；用拇指指腹缓慢点按画圈，配合深缓呼气，左右手腕交替各约 1 分钟。",
        "duration_sec": 15,
    },
    "AC-ACU-NEIGUAN": {
        "code": "AC-ACU-NEIGUAN",
        "name": "内关穴",
        "aliases": ("内关穴", "按揉内关", "轻揉内关", "点按内关", "内关"),
        "location_tip": "伸出前臂掌心朝上，在腕掌侧横纹正中向上量约三横指（2 寸）、两筋之间找到内关穴；用对侧拇指指腹轻柔按揉双侧各 1 分钟，微有酸胀感为度。",
        "duration_sec": 15,
    },
    "AC-ACU-TAICHONG": {
        "code": "AC-ACU-TAICHONG",
        "name": "太冲穴",
        "aliases": ("太冲穴", "按揉太冲", "轻揉太冲", "推揉太冲", "太冲"),
        "location_tip": "在足背第 1、2 跖骨间跖骨底结合部前方凹陷处找到太冲穴；用拇指指腹由脚踝向脚趾方向轻柔推揉双侧各 1 分钟，配合长呼气舒展肩颈。",
        "duration_sec": 15,
    },
    "AC-ACU-ZUSANLI": {
        "code": "AC-ACU-ZUSANLI",
        "name": "足三里",
        "aliases": ("足三里穴", "足三里"),
        "location_tip": "正坐屈膝，在外膝眼（犊鼻）直下四横指（3 寸）、胫骨前嵴外一横指处找到足三里；用拇指指腹平稳按揉双腿各 1.5~2 分钟，温热微酸胀为度。",
        "duration_sec": 15,
    },
    "AC-ACU-TAIYANG": {
        "code": "AC-ACU-TAIYANG",
        "name": "太阳穴",
        "aliases": ("太阳穴", "按揉太阳"),
        "location_tip": "先闭目远眺 20 秒，在眉梢与外眼角连线中点向后约一横指凹陷处找到太阳穴；用双手中指或食指指腹轻柔画圈按揉 30~40 秒，切勿用力猛压。",
        "duration_sec": 15,
    },
    "AC-ACU-YONGQUAN": {
        "code": "AC-ACU-YONGQUAN",
        "name": "涌泉穴",
        "aliases": ("涌泉穴", "按揉涌泉", "搓热涌泉", "擦涌泉"),
        "location_tip": "卷足时在足底前部人字纹凹陷处（约第 2、3 趾缝纹头端与足跟连线前 1/3 处）找到涌泉穴；睡前掌心搓热轻擦足心各 1 分钟，温和安神。",
        "duration_sec": 15,
    },
    "AC-ACU-HEGU": {
        "code": "AC-ACU-HEGU",
        "name": "合谷穴",
        "aliases": ("合谷穴", "按揉合谷", "轻揉合谷"),
        "location_tip": "在手背第 1、2 掌骨间，当第 2 掌骨桡侧的中点处（虎口并拢肌肉最高处）找到合谷穴；用对侧拇指轻柔按揉 1 分钟，孕期禁按。",
        "duration_sec": 15,
    },
    "AC-ACU-FENGCHI": {
        "code": "AC-ACU-FENGCHI",
        "name": "风池穴",
        "aliases": ("风池穴", "按揉风池", "轻揉风池"),
        "location_tip": "在后颈枕骨之下，胸锁乳突肌上端与斜方肌上端之间的凹陷处找到风池穴；双手拇指指腹温和向上轻揉 1 分钟，舒缓肩颈头沉。",
        "duration_sec": 15,
    },
    "AC-ACU-BAIHUI": {
        "code": "AC-ACU-BAIHUI",
        "name": "百会穴",
        "aliases": ("百会穴", "按揉百会", "轻叩百会", "点按百会"),
        "location_tip": "在头顶正中线与两耳尖连线的交点处找到百会穴；用中指指腹轻柔点按或顺时针摩抚 1 分钟，清神醒脑、舒缓头胀。",
        "duration_sec": 15,
    },
}

# 按出现位置匹配口语/正文推荐穴位（顺序优先覆盖高频核心穴位）
_ORDERED_ACUPOINT_CODES: tuple[str, ...] = (
    "AC-ACU-SHENMEN",
    "AC-ACU-NEIGUAN",
    "AC-ACU-TAICHONG",
    "AC-ACU-TAIYANG",
    "AC-ACU-ZUSANLI",
    "AC-ACU-YONGQUAN",
    "AC-ACU-HEGU",
    "AC-ACU-FENGCHI",
    "AC-ACU-BAIHUI",
)

_WUYIN_HYPHEN_MAP: dict[str, str] = {
    "gong": "wu-gong",
    "wu_gong": "wu-gong",
    "wu-gong": "wu-gong",
    "shang": "wu-shang",
    "wu_shang": "wu-shang",
    "wu-shang": "wu-shang",
    "jue": "wu-jiao",
    "jiao": "wu-jiao",
    "wu_jiao": "wu-jiao",
    "wu-jiao": "wu-jiao",
    "zhi": "wu-zhi",
    "wu_zhi": "wu-zhi",
    "wu-zhi": "wu-zhi",
    "yu": "wu-yu",
    "wu_yu": "wu-yu",
    "wu-yu": "wu-yu",
    "white_noise": "white-noise",
    "white-noise": "white-noise",
    "whitenoise": "white-noise",
    "stop": "stop",
}

_STOP_MUSIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(关闭|停止|关掉|停掉|暂停|别放|不要放|停一下).{0,8}(音乐|五音|古琴|伴眠|助眠|曲|白噪音|雨声)"),
    re.compile(r"(音乐|五音|古琴|白噪音).{0,6}(关了|停了|关闭|停止|关掉|暂停)"),
)

_PLAY_MUSIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(放|播|播放|来|开|开启|听|换)(一?首|一?段|一?曲|点|个)?.{0,10}(五音|古琴|音乐|助眠|伴眠|曲|宫调|宫音|商调|商音|角调|角音|徵调|徵音|羽调|羽音|白噪音|雨声)"),
    re.compile(r"(五音|古琴曲|助眠曲|伴眠曲|白噪音).{0,8}(哄我睡|助眠|伴眠|听听|播放)"),
)

_FADE_MIN_RE = re.compile(r"(15|30|60)\s*分钟")


def normalize_wuyin_hyphen_code(track_code: str | None) -> str | None:
    """对齐 L3 five_tone_tracks.json 与板端 /sdcard/baize/audio/wuyin/<track_code>.wav 标准连字符编码。"""
    if not track_code:
        return None
    key = track_code.strip().lower()
    return _WUYIN_HYPHEN_MAP.get(key)


def build_acupoint_card_msg(code: str, *, duration_sec: int = 15) -> dict[str, Any] | None:
    norm = (code or "").strip().upper()
    info = ACUPOINT_CARDS.get(norm)
    if info is None:
        return None
    return {
        "type": "baize.acupoint_card",
        "code": info["code"],
        "name": info["name"],
        "location_tip": info["location_tip"],
        "duration_sec": int(duration_sec if duration_sec > 0 else info["duration_sec"]),
    }


_MASSAGE_CUE_WORDS: tuple[str, ...] = ("按", "揉", "指腹", "打圈", "凹陷", "点按", "推", "摩", "搓")


def detect_acupoint_in_reply_text(
    assistant_text: str,
    user_text: str = "",
) -> dict[str, Any] | None:
    """防 LLM 漏吐 [[CMD]] action_card_code 确定性补强：扫描助手回复正文中最早明确建议按揉的预设保健穴位；
    若用户在提问中已点名某穴位且助手回复正在讲解按揉手法（省略了重复穴位名），同样精准补发对应穴位图卡。"""
    text = (assistant_text or "").strip()
    if not text:
        return None

    def _scan(src: str) -> str | None:
        best_pos: int | None = None
        best_code: str | None = None
        for code in _ORDERED_ACUPOINT_CODES:
            info = ACUPOINT_CARDS[code]
            for alias in info["aliases"]:
                pos = src.find(alias)
                if pos >= 0:
                    prefix = src[max(0, pos - 6) : pos]
                    if any(neg in prefix for neg in ("不要按", "禁止按", "切勿按", "忌按", "别按")):
                        continue
                    if best_pos is None or pos < best_pos:
                        best_pos = pos
                        best_code = code
                    break
        return best_code

    matched_code = _scan(text)
    if matched_code is None and user_text and any(k in text for k in _MASSAGE_CUE_WORDS):
        matched_code = _scan(user_text.strip())

    if matched_code is not None:
        return build_acupoint_card_msg(matched_code)
    return None


def pick_explicit_wuyin_track(text: str) -> str:
    """提取用户或回复文本中显式点名的五音调式连字符编码（未点名具体调式时返回空串）。"""
    return _pick_wuyin_track_from_text(text, default_track="")


def _pick_wuyin_track_from_text(text: str, default_track: str = "wu-yu") -> str:
    t = text or ""
    if any(k in t for k in ("徵调", "徵音", "五音徵", "养心")):
        return "wu-zhi"
    if any(k in t for k in ("羽调", "羽音", "五音羽", "补肾", "冬水")):
        return "wu-yu"
    if any(k in t for k in ("宫调", "宫音", "五音宫", "健脾")):
        return "wu-gong"
    if any(k in t for k in ("商调", "商音", "五音商", "润肺")):
        return "wu-shang"
    if any(k in t for k in ("角调", "角音", "五音角", "疏肝")):
        return "wu-jiao"
    if any(k in t for k in ("白噪音", "白噪", "雨声", "溪水声")):
        return "white-noise"
    return default_track


def detect_oral_wuyin_intent(
    user_text: str,
    assistant_text: str = "",
) -> dict[str, Any] | None:
    """当用户口头明确要求播放或关闭五音/古琴曲/白噪音助眠，但 LLM 漏吐 play_audio 时，确定性生成 baize.wuyin_ctrl。"""
    u = (user_text or "").strip()
    a = (assistant_text or "").strip()
    if not u:
        return None

    for pat in _STOP_MUSIC_PATTERNS:
        if pat.search(u):
            return {
                "type": "baize.wuyin_ctrl",
                "action": "stop",
                "track_code": "stop",
                "fade_minutes": 0,
            }

    matched_play = any(pat.search(u) for pat in _PLAY_MUSIC_PATTERNS)
    if not matched_play and any(
        kw in u for kw in ("哄我睡觉", "伴我入睡", "放点助眠", "来点五音", "来首古琴")
    ):
        matched_play = True

    if not matched_play:
        return None

    # 优先尊重用户点名的调式；若用户只说“放首五音/古琴曲哄我睡觉”，再看白泽回复里提到的调式，默认羽调助眠
    track = _pick_wuyin_track_from_text(u, default_track="")
    if not track:
        track = _pick_wuyin_track_from_text(a, default_track="wu-yu")

    fade_minutes = 30
    m = _FADE_MIN_RE.search(u) or _FADE_MIN_RE.search(a)
    if m:
        fade_minutes = int(m.group(1))

    return {
        "type": "baize.wuyin_ctrl",
        "action": "play",
        "track_code": track,
        "fade_minutes": fade_minutes,
    }


def build_wuyin_ctrl_from_effect(play_audio: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(play_audio, dict):
        return None
    act = str(play_audio.get("action") or "play").strip().lower()
    raw_track = str(play_audio.get("track_code") or play_audio.get("track") or "").strip()
    norm_track = normalize_wuyin_hyphen_code(raw_track)
    if act == "stop" or norm_track == "stop":
        return {
            "type": "baize.wuyin_ctrl",
            "action": "stop",
            "track_code": "stop",
            "fade_minutes": 0,
        }
    if not norm_track:
        return None
    fade_min_raw = play_audio.get("fade_minutes")
    fade_min = int(fade_min_raw) if isinstance(fade_min_raw, (int, float)) and int(fade_min_raw) > 0 else 30
    msg: dict[str, Any] = {
        "type": "baize.wuyin_ctrl",
        "action": "play",
        "track_code": norm_track,
        "fade_minutes": fade_min,
    }
    fade_override = play_audio.get("fade_seconds_override")
    if isinstance(fade_override, (int, float)) and int(fade_override) > 0:
        msg["fade_seconds_override"] = int(fade_override)
    return msg
