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

_CONTROL_ONLY_PHRASES = {
    "在吗",
    "白泽",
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
    "行",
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

_STRIP_PUNCT_RE = re.compile(r"[\s，。！？,.!?~～、]+")
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")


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
        first = user_texts[0].strip()
        title = (first[:8] + "的倾谈") if len(first) <= 6 else first[:10]
        summary = f"本次记录围绕“{first[:40]}”展开，已为你保留这段心境记录，可随时在星野回看或引星续谈。"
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
                if mem.importance >= 0.6:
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
            if m.role == "user" and m.content and m.content.strip()
        ]
        available_images = _extract_input_image_urls(req.messages)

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
        joined_compact = "".join(normalized_turns)
        if not available_images:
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
                or len(joined_compact) <= 3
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
            return WF2Result(
                status="degraded",
                archived=True,
                reason="llm_degraded_fallback",
                error_code=err_code,
                star=self._fallback_star(req, user_texts, available_images),
                memories=[],
            )


star_archive_workflow = StarArchiveWorkflow()
