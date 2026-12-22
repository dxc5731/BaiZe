"""WF1 三段式流式协议增量拆包器。

协议格式（由大模型单次流式输出，B 侧在生成器内实时拆包，绝不把原始标签甩给 A 或 C）：
1. 首行微标签：``[META] {"expression": "...", "emotion_tag": "...", "action_card_code": null}\n``
2. 流式纯净正文：逐片去除 Markdown 星号/标题符号与 Emoji，立即下发 ``text_delta``，保证低延迟与 TTS 友好；
3. 尾部可选指令块：``[[CMD]] {"side_effects": [...], "control_cmd": {...}}``

容错设计：
- 支持任意 token 边界切分（即使 ``[META]`` 或 ``[[CMD]]`` 被拆成逐字符流也能精准识别）；
- 若模型未输出 ``[META]`` 首行，自动平滑退化为正文流，不丢字、不报错；
- 尾部仅缓冲至多 ``len("[[CMD]]")`` 长度的潜在前缀，零阻塞流式吐字。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, get_args

from pydantic import TypeAdapter, ValidationError

from app.workflows.contracts import (
    ControlCommandType,
    ExpressionType,
    VoiceSwitch,
    WF1SideEffect,
)

META_PREFIX = "[META]"
CMD_MARKER = "[[CMD]]"
_VALID_EXPRESSIONS = {"happy", "proud", "empathetic", "sad", "encourage", "surprised", "calm", "thinking", "sleepy"}
_VALID_COMMANDS = {"command.display", "command.voice", "command.light"}
_SIDE_EFFECT_ADAPTER = TypeAdapter(WF1SideEffect)

# 清理 Markdown 标记与常见 Emoji，保障 TTS 朗读纯净
_MARKDOWN_STRIP = re.compile(r"[*`#]+")
_EMOJI_STRIP = re.compile(
    "["
    "\U0001F300-\U0001F6FF"
    "\U0001F900-\U0001FAFF"
    "\U00002600-\U000027BF"
    "]+",
    flags=re.UNICODE,
)


def sanitize_spoken_chunk(text: str) -> str:
    cleaned = _MARKDOWN_STRIP.sub("", text)
    cleaned = _EMOJI_STRIP.sub("", cleaned)
    return cleaned


@dataclass
class ParsedControlCommand:
    command_type: ControlCommandType
    payload: dict[str, Any] = field(default_factory=dict)
    ttl_seconds: int = 30
    priority: str = "normal"


@dataclass
class ParsedProtocolResult:
    expression: ExpressionType = "calm"
    emotion_tag: str = "calm"
    action_card_code: str | None = None
    switch_voice: VoiceSwitch | None = None
    side_effects: list[WF1SideEffect] = field(default_factory=list)
    control_cmd: ParsedControlCommand | None = None


class ThreePartStreamParser:
    """增量状态机：``header -> body -> cmd``。"""

    def __init__(self, valid_action_codes: set[str] | None = None) -> None:
        self._state = "header"
        self._header_buf = ""
        self._body_tail_buf = ""
        self._cmd_buf = ""
        self._body_emitted = False
        self._valid_action_codes = valid_action_codes
        self.header_parsed = False
        self.header_done = False
        self.result = ParsedProtocolResult()

    def _parse_header_line(self, line: str) -> None:
        raw = line[len(META_PREFIX):].strip()
        if not raw:
            return
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(obj, dict):
            return
        self.header_parsed = True
        expr = obj.get("expression")
        if expr in _VALID_EXPRESSIONS:
            self.result.expression = expr
        emo = obj.get("emotion_tag")
        if isinstance(emo, str) and emo.strip():
            self.result.emotion_tag = emo.strip()[:32]
        if "switch_voice" in obj:
            voice = obj["switch_voice"]
            self.result.switch_voice = voice if voice in get_args(VoiceSwitch) else "keep"
        code = obj.get("action_card_code")
        if isinstance(code, str) and code.strip():
            clean_code = code.strip()
            if self._valid_action_codes is None or clean_code in self._valid_action_codes:
                self.result.action_card_code = clean_code

    def _parse_cmd_block(self) -> None:
        raw = self._cmd_buf.strip()
        if not raw:
            return
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(obj, dict):
            return

        effects = obj.get("side_effects")
        if isinstance(effects, list):
            for item in effects:
                try:
                    self.result.side_effects.append(_SIDE_EFFECT_ADAPTER.validate_python(item))
                except ValidationError:
                    continue

        cmd = obj.get("control_cmd")
        if isinstance(cmd, dict) and cmd.get("command_type") in _VALID_COMMANDS:
            ttl = cmd.get("ttl_seconds", 30)
            if not isinstance(ttl, int) or not (1 <= ttl <= 300):
                ttl = 30
            priority = cmd.get("priority", "normal")
            if priority not in {"low", "normal", "high"}:
                priority = "normal"
            self.result.control_cmd = ParsedControlCommand(
                command_type=cmd["command_type"],
                payload=cmd.get("payload") if isinstance(cmd.get("payload"), dict) else {},
                ttl_seconds=ttl,
                priority=priority,
            )

    def _consume_body(self, text: str) -> list[str]:
        out: list[str] = []
        buf = self._body_tail_buf + text

        idx = buf.find(CMD_MARKER)
        if idx != -1:
            before = buf[:idx].rstrip("\r\n")
            after = buf[idx + len(CMD_MARKER):]
            self._body_tail_buf = ""
            self._state = "cmd"
            self._cmd_buf += after
            clean = sanitize_spoken_chunk(before)
            if clean:
                out.append(clean)
            return out

        # 保留末尾可能是 CMD_MARKER 前缀的至多 len(CMD_MARKER)-1 个字符
        keep = 0
        max_check = min(len(buf), len(CMD_MARKER) - 1)
        for length in range(max_check, 0, -1):
            if CMD_MARKER.startswith(buf[-length:]):
                keep = length
                break

        emit_part = buf[:-keep] if keep else buf
        self._body_tail_buf = buf[-keep:] if keep else ""
        if not self._body_emitted:
            emit_part = emit_part.lstrip("\r\n")
        clean = sanitize_spoken_chunk(emit_part)
        if clean:
            self._body_emitted = True
            out.append(clean)
        return out

    def feed(self, chunk: str) -> list[str]:
        """喂入一个原始 LLM 文本片，返回当前可立即下发的纯净正文分片列表。"""
        if not chunk:
            return []

        if self._state == "cmd":
            self._cmd_buf += chunk
            return []

        if self._state == "body":
            return self._consume_body(chunk)

        # state == "header"
        self._header_buf += chunk
        stripped_leading = self._header_buf.lstrip("\r\n ")

        # 还没拿到足够字符判断是否为 [META]
        if len(stripped_leading) < len(META_PREFIX):
            if META_PREFIX.startswith(stripped_leading):
                return []
            # 确定不是 [META] 开头，直接转入正文态
            self._state = "body"
            self.header_done = True
            pending = self._header_buf
            self._header_buf = ""
            return self._consume_body(pending)

        if not stripped_leading.startswith(META_PREFIX):
            # 模型未输出微标签，优雅降级为纯正文
            self._state = "body"
            self.header_done = True
            pending = self._header_buf
            self._header_buf = ""
            return self._consume_body(pending)

        # 已确认以 [META] 开头，等待首行换行符结束
        nl_idx = stripped_leading.find("\n")
        if nl_idx == -1:
            # 保护：若异常长行超过 600 字符仍无换行，回退正文避免卡死
            if len(stripped_leading) > 600:
                self._state = "body"
                self.header_done = True
                pending = self._header_buf
                self._header_buf = ""
                return self._consume_body(pending)
            return []

        header_line = stripped_leading[:nl_idx].strip()
        rest = stripped_leading[nl_idx + 1:]
        self._parse_header_line(header_line)
        self._header_buf = ""
        self._state = "body"
        self.header_done = True
        if rest:
            return self._consume_body(rest)
        return []

    def finalize(self) -> list[str]:
        """流结束时冲刷残余缓冲并解析尾部指令块。"""
        out: list[str] = []
        if self._state == "header" and self._header_buf:
            stripped = self._header_buf.lstrip("\r\n ")
            if stripped.startswith(META_PREFIX):
                self._parse_header_line(stripped)
            else:
                clean = sanitize_spoken_chunk(self._header_buf)
                if clean:
                    out.append(clean)
            self._header_buf = ""
        elif self._state == "body" and self._body_tail_buf:
            clean = sanitize_spoken_chunk(self._body_tail_buf)
            if clean:
                out.append(clean)
            self._body_tail_buf = ""
        elif self._state == "cmd":
            self._parse_cmd_block()
        return out
