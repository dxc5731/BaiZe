"""WF2：“四象·二十八星宿”会话关闭凝星归档工作流。

职责边界：
- 100% 无状态：B 只根据完整消息列表和近 5 颗星返回 ``WF2Result``，由 A 侧负责落库 ``stars`` / ``memories`` 与推送通知；
- 价值过滤：访客态、空对话或纯控制短指令返回 ``archived=False``；
- 真实模型接入：配置 API Key 时调用 ``AsyncLLMClient.complete_json`` 并严格校验四象/28 宿/六色与典籍小注；
- 异常兜底：模型超时或 JSON 校验失败时返回规则兜底星（``status="degraded"``），不丢用户凝星体验。
"""

from __future__ import annotations

import json
import re

from pydantic import ValidationError

from app.workflows.contracts import (
    FOUR_SYMBOL_HOSTS,
    WF2_TIMEOUT_SECONDS,
    EmotionType,
    FourSymbol,
    HistoryMessage,
    MemoryItem,
    StarColor,
    StarHost,
    WF2CareDetail,
    WF2Input,
    WF2ProfileClues,
    WF2Result,
    WF2StarPayload,
    WorkflowErrorCode,
    utcnow,
)
from app.workflows.knowledge_loader import get_classic_note, load_prompt
from app.workflows.llm_client import AsyncLLMClient, LLMError
from app.workflows.empathy_kernel import is_config_command_memory

_CONTROL_ONLY_PHRASES = {
    "在吗",
    "白泽",
    "白泽白泽",
    "你好",
    "调小音量",
    "调大音量",
    "闭上眼睛",
    "关闭灵眸",
    "开启灵眸",
    "停止播放",
    "测试",
}

_LOW_VALUE_FILLERS = {
    "嗯",
    "嗯嗯",
    "哦",
    "哦哦",
    "好的",
    "好吧",
    "好",
    "行",
    "可",
    "有",
    "这个",
    "那个",
    "这的",
    "嗯这个",
    "收到",
    "知道啦",
    "知道了",
    "哈哈",
    "哈哈哈",
    "谢谢",
    "拜拜",
    "再见",
    "晚安",
    "早安",
    "ok",
    "OK",
}

_SINGLE_CHAR_INTERJECTIONS = frozenset(
    {"嗯", "啊", "哦", "呃", "唔", "哈", "唉", "噢", "诶", "好", "行", "对", "是", "可", "有", "这", "那", "的", "了", "呢", "吧", "呀", "嘛"}
)
_NON_SPEECH_PLACEHOLDER_RE = re.compile(r"^(?:\[无声[^\]]*\]|（(?:用户|主人)安静地[^）]*）)$")
_STRIP_PUNCT_RE = re.compile(r"[\s，。！？,.!?~～、：:“”\"'（）()\[\]【】…—-]+")
_LEADING_FILLER_RE = re.compile(r"^[嗯啊哦呃唔唉噢诶]+")
_BOARD_AUTO_CAPTURE_RE = re.compile(
    r"(?:^|[/_.-])(?:t0|t1|t2|t3|rep_clean_t\d*|rep_t\d*|silent|proactive|temporal_collage|collage)(?:[/_.-]|\d|$)",
    re.IGNORECASE,
)
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")


def is_board_auto_capture_url(url: str | None) -> bool:
    """识别板端后台自动抓拍锚点帧（t0/t1/t2/t3/rep_t/rep_clean_t/silent/collage），此类图片绝不豁免短废话凝星过滤。"""
    if not url:
        return False
    clean_path = str(url).strip().split("?", 1)[0]
    filename = clean_path.rsplit("/", 1)[-1]
    return bool(_BOARD_AUTO_CAPTURE_RE.search(filename) or _BOARD_AUTO_CAPTURE_RE.search(clean_path))


def has_explicit_album_moment_attachment(messages: list[Any]) -> bool:
    """识别用户显式口头触发的 640x480 拍照留念附件（photo_role == 'album_moment' 或 moment_hd_*）。"""
    for msg in messages:
        atts = getattr(msg, "attachments", None)
        if not isinstance(atts, list):
            continue
        for item in atts:
            if isinstance(item, dict):
                if str(item.get("photo_role") or "").lower() == "album_moment":
                    return True
                u = str(item.get("url") or "")
                if "moment_hd" in u.lower():
                    return True
            elif isinstance(item, str) and "moment_hd" in item.lower():
                return True
    return False


def count_substantive_user_hanzi(text: str | None) -> int:
    """统计单条 user 消息的有效实质发言汉字数（剔除无声占位标记、标点与单字语气词）。"""
    raw = (text or "").strip()
    if not raw or _NON_SPEECH_PLACEHOLDER_RE.match(raw):
        return 0
    compact = _STRIP_PUNCT_RE.sub("", raw)
    if not compact:
        return 0
    if compact in _CONTROL_ONLY_PHRASES or compact in _LOW_VALUE_FILLERS:
        return 0
    if len(compact) == 1 and compact in _SINGLE_CHAR_INTERJECTIONS:
        return 0
    trimmed = _LEADING_FILLER_RE.sub("", compact)
    if not trimmed or trimmed in _LOW_VALUE_FILLERS or (len(trimmed) == 1 and trimmed in _SINGLE_CHAR_INTERJECTIONS):
        return 0
    hanzi_count = len(re.findall(r"[\u4e00-\u9fff]", trimmed))
    alnum_words = len(re.findall(r"[A-Za-z0-9]{2,}", trimmed))
    return hanzi_count + alnum_words


def _extract_input_image_urls(messages: list[HistoryMessage]) -> list[str]:
    """从输入消息附件中提取真实图片 URL 白名单（禁止虚构或引入非图附件）。"""
    urls: list[str] = []
    seen: set[str] = set()
    for msg in messages:
        for att in msg.attachments or []:
            if not isinstance(att, dict):
                continue
            raw_url = att.get("url") or att.get("image_url") or att.get("file_url")
            if not isinstance(raw_url, str):
                continue
            url = raw_url.strip()
            if not url or url in seen:
                continue
            kind = str(att.get("type") or att.get("kind") or "").lower()
            mime = str(att.get("mime_type") or att.get("content_type") or "").lower()
            path_part = url.lower().split("?", 1)[0]
            is_image = (
                (mime.startswith("image/") if mime else False)
                or (kind in {"image", "photo", "hd_capture", "capture"} if kind else False)
                or (
                    not mime
                    and not kind
                    and (
                        url.startswith("data:image/")
                        or path_part.endswith(_IMAGE_EXTS)
                        or "/uploads/" in url
                    )
                )
            )
            if is_image:
                seen.add(url)
                urls.append(url)
    return urls


class StarArchiveWorkflow:
    """WF2 凝星归档工作流（支持真实 LLM + 离线确定性规则兜底）。"""

    def __init__(self, llm_client: AsyncLLMClient | None = None) -> None:
        self._llm = llm_client if llm_client is not None else AsyncLLMClient()

    def _classify_mock(
        self, combined_text: str
    ) -> tuple[FourSymbol, StarHost, StarColor, EmotionType, str, list[str]]:
        # 1. 北方玄武（睡眠、饮食、起居与躯体疲惫）— 同一情绪下不同事件落入不同星宿
        if any(k in combined_text for k in ("失眠", "睡不好", "睡不着", "早醒", "多梦", "做梦", "入睡")):
            return ("xuanwu", "虚", "xuanming", "kong", "bedtime", ["睡眠", "调养"])
        if any(k in combined_text for k in ("熬夜", "通宵", "凌晨", "作息")):
            return ("xuanwu", "室", "xuanming", "kong", "bedtime", ["熬夜作息", "调养"])
        if any(k in combined_text for k in ("胃", "肚子", "胀气", "消化", "饮食", "外卖", "食欲")):
            return ("xuanwu", "女", "xuanming", "kong", "daily", ["脾胃饮食", "调养"])
        if any(k in combined_text for k in ("怕冷", "受凉", "手脚冰凉", "降温", "换季", "感冒")):
            return ("xuanwu", "危", "xuanming", "kong", "daily", ["换季保暖", "起居"])
        if any(k in combined_text for k in ("累", "疲惫", "肩颈", "头痛", "久坐", "腰酸", "没精神", "喝水", "睡")):
            return ("xuanwu", "牛", "xuanming", "kong", "daily", ["身体疲惫", "起居"])

        # 2. 西方白虎（焦虑、委屈、迷茫、压力与烦躁疏导）— 显性情绪困扰优先于泛泛职场/学业词汇，同情绪按事件落入不同星宿
        if any(k in combined_text for k in ("委屈", "流泪", "想哭", "被误解", "难过", "伤心")):
            return ("baihu", "毕", "shuangyue", "you", "reflection", ["委屈疏导", "倾诉"])
        if any(k in combined_text for k in ("迷茫", "困惑", "不知道往哪走", "不知道怎么选")):
            return ("baihu", "奎", "shuangyue", "you", "reflection", ["迷茫探索", "倾诉"])
        if any(k in combined_text for k in ("内耗", "崩溃", "喘不过气", "压抑", "积压了很多压力")):
            return ("baihu", "娄", "shuangyue", "you", "reflection", ["压力内耗", "倾诉"])
        if any(k in combined_text for k in ("生气", "愤怒", "气死", "烦躁", "火大", "甩锅")):
            return ("baihu", "昴", "cangdai", "nu", "reflection", ["情绪宣泄", "倾诉"])
        if any(k in combined_text for k in ("焦虑", "发慌", "不安", "担心出岔子")):
            return ("baihu", "参", "shuangyue", "you", "reflection", ["焦虑疏导", "倾诉"])

        # 3. 东方苍龙（学业、职场、项目与成长节点）— 同一思虑情绪下按事件落入不同星宿
        if any(k in combined_text for k in ("面试", "求职", "入职", "新岗位", "启程")):
            return ("qinglong", "角", "hupo", "si", "work", ["求职面试", "思虑"])
        if any(k in combined_text for k in ("答辩", "毕业", "收官", "结项", "汇报")):
            return ("qinglong", "尾", "hupo", "si", "study", ["答辩收官", "思虑"])
        if any(k in combined_text for k in ("考试", "复习", "论文", "作业", "考研", "课程")):
            return ("qinglong", "氐", "hupo", "si", "study", ["学业备考", "思虑"])
        if any(k in combined_text for k in ("项目", "方案", "策划", "需求", "代码", "上线")):
            return ("qinglong", "房", "hupo", "si", "work", ["项目推进", "思虑"])
        if any(k in combined_text for k in ("加班", "工作", "职场", "同事", "老板", "业绩")):
            return ("qinglong", "亢", "hupo", "si", "work", ["职场节奏", "思虑"])

        # 3B. 其余一般压力/紧张/烦恼兜底归入白虎参宿
        if any(k in combined_text for k in ("压力", "紧张", "慌", "担心", "烦")):
            return ("baihu", "参", "shuangyue", "you", "reflection", ["焦虑疏导", "倾诉"])

        # 4. 南方朱雀（亲友、恋爱、出行与日常松弛生活）— 同一喜/和情绪下按事件落入不同星宿
        if any(k in combined_text for k in ("朋友", "聚餐", "闺蜜", "聚会", "老友", "聊天")):
            return ("zhuque", "张", "danzhu", "xi", "social", ["好友相聚", "社交"])
        if any(k in combined_text for k in ("对象", "恋爱", "伴侣", "约会", "喜欢的人", "牵手")):
            return ("zhuque", "柳", "danzhu", "xi", "social", ["亲密陪伴", "情感"])
        if any(k in combined_text for k in ("旅行", "出游", "海边", "爬山", "散步", "看展", "拍照", "夕阳")):
            return ("zhuque", "翼", "danzhu", "xi", "daily", ["出行见闻", "生活"])
        if any(k in combined_text for k in ("家人", "爸妈", "回家", "做饭", "下厨", "打扫", "阳台", "晒太阳")):
            return ("zhuque", "井", "wenyu", "he", "daily", ["居家日常", "安和"])
        if any(k in combined_text for k in ("开心", "高兴", "顺利", "治愈", "惊喜", "满足")):
            return ("zhuque", "星", "danzhu", "xi", "daily", ["舒心时刻", "喜悦"])
        return ("zhuque", "轸", "wenyu", "he", "daily", ["日常倾谈", "陪伴"])

    def _fallback_star(
        self, req: WF2Input, user_texts: list[str], available_images: list[str]
    ) -> WF2StarPayload:
        first_raw = user_texts[0].strip()
        first_clean = _STRIP_PUNCT_RE.sub("", first_raw) or "今日心语"
        title = (first_clean[:8] + "之记") if len(first_clean) <= 6 else first_clean[:10]
        summary = f"本次记录围绕“{first_raw[:40]}”展开，已为你保留这段心境记录，可随时在星野回看或引星续谈。"
        return WF2StarPayload(
            title=title,
            summary=summary,
            four_symbol="xuanwu",
            star_host="壁",
            color="wenyu",
            emotion_type="he",
            scene_tag="daily",
            tags=["倾谈记录"],
            source=req.source,
            star_time=req.client_time or utcnow(),
            classic_note=get_classic_note("xuanwu", "壁", "wenyu"),
            care_note="本次凝星已按温和默认归档保留，建议放松肩颈、喝杯温水休整片刻。",
            scene_image_urls=available_images[:3],
        )

    async def _run_llm(self, req: WF2Input, available_images: list[str]) -> WF2Result:
        prompt = load_prompt("wf2_star_archive_zh_v1.txt")
        payload = json.dumps(
            {
                "session_id": req.session_id,
                "source": req.source,
                "client_time": (req.client_time or utcnow()).isoformat(),
                "available_image_urls": available_images,
                "messages": [
                    {"role": m.role, "content": m.content}
                    for m in req.messages[-30:]
                ],
                "recent_stars": [
                    {
                        "title": s.title,
                        "four_symbol": s.four_symbol,
                        "star_host": s.star_host,
                    }
                    for s in req.recent_stars[:5]
                ],
            },
            ensure_ascii=False,
        )
        raw, _ = await self._llm.complete_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": f"INPUT_JSON:\n{payload}"},
            ],
            temperature=0.2,
            max_tokens=1200,
            timeout_seconds=WF2_TIMEOUT_SECONDS,
        )

        archived = bool(raw.get("archived", False))
        if not archived:
            return WF2Result(
                status="ok",
                archived=False,
                reason=str(raw.get("reason") or "insufficient_content"),
                star=None,
                memories=[],
                profile_clues=None,
            )

        raw_star = dict(raw.get("star") or {})
        raw_star.setdefault("source", req.source)
        raw_star.setdefault("star_time", (req.client_time or utcnow()).isoformat())

        # 宽容归一化云端大模型偶发输出的中文别名或带“宿”字后缀（如 "虚宿"->"虚"、"北方玄武"->"xuanwu"、"玄冥蓝"->"xuanming"）
        host_raw = str(raw_star.get("star_host") or "").strip().replace("宿", "")
        if len(host_raw) > 1:
            for cand_hosts in FOUR_SYMBOL_HOSTS.values():
                for ch in cand_hosts:
                    if ch in host_raw:
                        host_raw = ch
                        break
        sym_map = {
            "qinglong": "qinglong", "青龙": "qinglong", "苍龙": "qinglong", "东方苍龙": "qinglong", "东方青龙": "qinglong",
            "zhuque": "zhuque", "朱雀": "zhuque", "南方朱雀": "zhuque",
            "baihu": "baihu", "白虎": "baihu", "西方白虎": "baihu",
            "xuanwu": "xuanwu", "玄武": "xuanwu", "北方玄武": "xuanwu",
        }
        sym_norm = sym_map.get(str(raw_star.get("four_symbol") or "").strip().lower()) or sym_map.get(
            str(raw_star.get("four_symbol") or "").strip()
        )
        for sym_key, sym_hosts in FOUR_SYMBOL_HOSTS.items():
            if host_raw in sym_hosts:
                raw_star["star_host"] = host_raw
                raw_star["four_symbol"] = sym_key
                sym_norm = sym_key
                break
        else:
            if sym_norm in FOUR_SYMBOL_HOSTS:
                raw_star["four_symbol"] = sym_norm
                raw_star["star_host"] = FOUR_SYMBOL_HOSTS[sym_norm][0]

        color_raw = str(raw_star.get("color") or "").strip().lower()
        color_aliases = {
            "danzhu": "danzhu", "丹朱": "danzhu", "丹朱赤": "danzhu", "赤": "danzhu",
            "hupo": "hupo", "琥珀": "hupo", "琥珀黄": "hupo", "黄": "hupo",
            "shuangyue": "shuangyue", "霜月": "shuangyue", "霜月白": "shuangyue", "白": "shuangyue",
            "cangdai": "cangdai", "苍黛": "cangdai", "苍黛青": "cangdai", "青": "cangdai",
            "xuanming": "xuanming", "玄冥": "xuanming", "玄冥蓝": "xuanming", "蓝": "xuanming",
            "wenyu": "wenyu", "温玉": "wenyu", "温玉莹": "wenyu",
        }
        for ck, cv in color_aliases.items():
            if color_raw == ck or (len(ck) >= 2 and ck in str(raw_star.get("color") or "")):
                raw_star["color"] = cv
                break

        emo_raw = str(raw_star.get("emotion_type") or "").strip().lower()
        emo_aliases = {
            "xi": "xi", "喜": "xi",
            "si": "si", "思": "si",
            "you": "you", "忧": "you", "悲": "you",
            "nu": "nu", "怒": "nu",
            "kong": "kong", "恐": "kong", "惊": "kong",
            "he": "he", "和": "he", "平": "he",
        }
        if emo_raw in emo_aliases:
            raw_star["emotion_type"] = emo_aliases[emo_raw]
        elif str(raw_star.get("emotion_type") or "").strip() in emo_aliases:
            raw_star["emotion_type"] = emo_aliases[str(raw_star.get("emotion_type") or "").strip()]
        elif raw_star.get("color") in {"danzhu", "hupo", "shuangyue", "cangdai", "xuanming", "wenyu"}:
            raw_star["emotion_type"] = {
                "danzhu": "xi", "hupo": "si", "shuangyue": "you",
                "cangdai": "nu", "xuanming": "kong", "wenyu": "he",
            }[raw_star["color"]]

        if isinstance(raw_star.get("tags"), str):
            raw_star["tags"] = [t.strip() for t in re.split(r"[,，、\s]+", raw_star["tags"]) if t.strip()]
        if not isinstance(raw_star.get("care_detail"), dict):
            raw_star["care_detail"] = None

        # 严格白名单校验 scene_image_urls：无图输入强制 []，有图输入严禁出现未提供的虚构链接
        allowed_set = set(available_images)
        raw_scene_urls = raw_star.get("scene_image_urls")
        if not available_images:
            filtered_urls: list[str] = []
        elif isinstance(raw_scene_urls, list):
            filtered_urls = []
            for item in raw_scene_urls:
                if isinstance(item, str):
                    cleaned = item.strip()
                    if cleaned in allowed_set and cleaned not in filtered_urls:
                        filtered_urls.append(cleaned)
            if not filtered_urls:
                filtered_urls = available_images[:3]
        else:
            filtered_urls = available_images[:3]
        raw_star["scene_image_urls"] = filtered_urls

        star = WF2StarPayload.model_validate(raw_star)
        if not star.classic_note:
            star = star.model_copy(
                update={"classic_note": get_classic_note(star.four_symbol, star.star_host, star.color)}
            )

        memories: list[MemoryItem] = []
        for item in raw.get("memories") or []:
            try:
                mem = MemoryItem.model_validate(
                    {
                        **item,
                        "evidence": item.get("evidence")
                        or {"source": "session", "session_id": req.session_id},
                    }
                )
                if mem.importance >= 0.6 and not is_config_command_memory(mem.content):
                    memories.append(mem)
            except (ValidationError, TypeError):
                continue

        clues = None
        if isinstance(raw.get("profile_clues"), dict):
            clues = WF2ProfileClues.model_validate(raw["profile_clues"])

        return WF2Result(
            status="ok",
            archived=True,
            reason=None,
            star=star,
            memories=memories,
            profile_clues=clues,
        )

    async def run(self, req: WF2Input) -> WF2Result:
        """执行凝星归档，永不向外抛未捕获异常。"""
        user_texts = [
            m.content.strip()
            for m in req.messages
            if m.role == "user"
            and m.content
            and m.content.strip()
            and not _NON_SPEECH_PLACEHOLDER_RE.match(m.content.strip())
        ]
        available_images = _extract_input_image_urls(req.messages)
        explicit_photo_moment = has_explicit_album_moment_attachment(req.messages)
        # 硬件端会话默认后台抓拍（source=="device" 或 t0..t3/rep_t/silent）绝不可豁免短废话过滤网；
        # 唯独用户明确下达“帮我拍张照”触发的 album_moment 高清留影可正常归档纪念星！
        is_device_auto_capture = (
            (req.source == "device") or any(is_board_auto_capture_url(u) for u in available_images)
        ) and not explicit_photo_moment
        has_exempting_user_photo = bool(available_images) and not is_device_auto_capture

        if req.is_guest:
            return WF2Result(
                status="ok",
                archived=False,
                reason="guest_session",
                star=None,
                memories=[],
            )

        if not user_texts:
            return WF2Result(
                status="ok",
                archived=False,
                reason="insufficient_content",
                star=None,
                memories=[],
            )

        normalized_turns = [_STRIP_PUNCT_RE.sub("", t) for t in user_texts]
        joined = " ".join(user_texts)
        substantive_hanzi = sum(count_substantive_user_hanzi(t) for t in user_texts)

        if not has_exempting_user_photo:
            if all(t in _CONTROL_ONLY_PHRASES for t in normalized_turns if t):
                return WF2Result(
                    status="ok",
                    archived=False,
                    reason="control_only",
                    star=None,
                    memories=[],
                )
            if (
                all(t in (_CONTROL_ONLY_PHRASES | _LOW_VALUE_FILLERS) for t in normalized_turns if t)
                or substantive_hanzi < 6
            ):
                return WF2Result(
                    status="ok",
                    archived=False,
                    reason="insufficient_content",
                    star=None,
                    memories=[],
                )

        try:
            if self._llm.is_configured:
                return await self._run_llm(req, available_images)

            four_symbol, star_host, color, emotion_type, scene_tag, tags = self._classify_mock(joined)
            snippet = user_texts[0][:10]
            title = snippet if 4 <= len(snippet) <= 10 else f"{snippet[:6]}之记"
            if len(title) < 4:
                title = f"今日倾谈·{star_host}宿"
            source_lead = {
                "diary": "你在本次手记中记录了",
                "device": "你在本次桌宠倾谈中提到",
                "app": "你在本次倾谈中提到",
            }.get(req.source, "你在本次倾谈中提到")
            summary = (
                f"{source_lead}“{joined[:60]}”。"
                "这段感受已被细心收进星野，之后随时可以回看重评或发起引星续谈。"
            )
            late_night = bool(req.client_time and (req.client_time.hour >= 23 or req.client_time.hour < 5))
            care_note_text = (
                "建议睡前减少屏幕刺激，配合四七八呼吸（AC-BREATHE-478）与温水放松。"
                if scene_tag == "bedtime"
                else "宜适度离开屏幕起身活动，按揉内关或太冲穴 2 分钟舒展身心。"
            )

            star = WF2StarPayload(
                title=title,
                summary=summary,
                four_symbol=four_symbol,
                star_host=star_host,
                color=color,
                emotion_type=emotion_type,
                scene_tag=scene_tag,
                tags=tags,
                source=req.source,
                star_time=req.client_time or utcnow(),
                classic_note=get_classic_note(four_symbol, star_host, color),
                care_note=care_note_text,
                care_detail=WF2CareDetail(
                    acupoint_code="AC-BREATHE-478" if scene_tag == "bedtime" else None,
                    late_night_flag=late_night,
                ),
                scene_image_urls=available_images[:3],
            )

            memories: list[MemoryItem] = []
            stress_keywords: list[str] = []
            if any(k in joined for k in ("加班", "失眠", "睡不好", "压力")):
                memories.append(
                    MemoryItem(
                        type="ongoing_stress",
                        content=f"近期存在疲惫或睡眠困扰：{user_texts[0][:30]}",
                        importance=0.7,
                        status="active",
                        evidence={"source": "session", "session_id": req.session_id},
                    )
                )
                stress_keywords.append("睡眠与疲惫")

            return WF2Result(
                status="ok",
                archived=True,
                reason=None,
                star=star,
                memories=memories,
                profile_clues=WF2ProfileClues(
                    stress_keywords=stress_keywords,
                    suggested_ignore_foods=[],
                    habit_clues=[],
                ),
            )
        except Exception as exc:
            err_code: WorkflowErrorCode = (
                exc.code  # type: ignore[assignment]
                if isinstance(exc, LLMError) and exc.code in {"wf_timeout", "llm_failed", "invalid_output"}
                else "invalid_output"
                if isinstance(exc, ValidationError)
                else "llm_failed"
            )
            if not has_exempting_user_photo and substantive_hanzi < 8:
                return WF2Result(
                    status="degraded",
                    archived=False,
                    reason="insufficient_content",
                    error_code=err_code,
                    star=None,
                    memories=[],
                )
            return WF2Result(
                status="degraded",
                archived=True,
                reason="llm_degraded_fallback",
                error_code=err_code,
                star=self._fallback_star(req, user_texts, available_images),
                memories=[],
            )


star_archive_workflow = StarArchiveWorkflow()
