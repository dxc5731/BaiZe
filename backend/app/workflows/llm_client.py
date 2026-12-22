"""统一异步大模型客户端（OpenAI 兼容协议：通义千问主 / DeepSeek 备 + 多模态视觉路由）。

特性：
- 仅依赖后端已有的 ``httpx>=0.27``，不引入额外 SDK；
- 主备自动降级（通义千问 DashScope -> DeepSeek），支持首字超时与总超时保护；
- 支持多模态视觉模型路由（``qwen-vl-plus`` 等）：若仅配置纯文本模型（如 DeepSeek），
  传入 ``image_url`` 时会自动安全降级为文字说明，避免 400 协议错误；
- 自动脱敏 ``sk-...`` 密钥，日志与错误绝不泄露凭证；
- 内置 JSON 围栏解包（借鉴 Empathy single_fence_json_v1）；
- 未配置 API Key 时 ``is_configured == False``，工作流无缝回退至离线内核模式。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

_SECRET_PATTERN = re.compile(r"sk-[A-Za-z0-9_-]{8,}")
_FENCE_PATTERN = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL | re.IGNORECASE)


class LLMError(RuntimeError):
    """大模型调用统一异常。"""

    def __init__(self, code: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class ProviderEndpoint:
    name: str
    base_url: str
    api_key: str
    model: str
    extra_body: dict[str, Any] | None = None
    supports_vision: bool = False


def redact_secrets(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    result = text
    for secret in extra_secrets:
        if secret:
            result = result.replace(secret, "[REDACTED]")
    return _SECRET_PATTERN.sub("[REDACTED]", result)


def strip_json_fence(raw: str) -> str:
    """仅解包最外层单个 JSON 代码围栏，不做模糊语法修补。"""
    text = (raw or "").strip()
    match = _FENCE_PATTERN.match(text)
    if match:
        return match.group(1).strip()
    return text


def parse_strict_json(raw: str) -> dict[str, Any]:
    """解析严格 JSON 对象；解包单个围栏后若仍非法则抛出 LLMError(invalid_output)。"""
    cleaned = strip_json_fence(raw)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMError("invalid_output", f"模型输出非合法 JSON: {exc.msg}", retryable=True) from exc
    if not isinstance(parsed, dict):
        raise LLMError("invalid_output", "模型输出顶层必须为 JSON 对象", retryable=True)
    return parsed


def _first_env(*names: str) -> str:
    for name in names:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    return ""


def _downgrade_multimodal_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """当目标模型不支持视觉输入时，把 image_url 数组安全降级为纯文本说明，防止 400 报错。"""
    converted: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            converted.append(msg)
            continue
        text_parts: list[str] = []
        image_count = 0
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text" and isinstance(part.get("text"), str):
                text_parts.append(part["text"])
            elif part.get("type") == "image_url":
                image_count += 1
        merged = "\n".join(p for p in text_parts if p.strip())
        if image_count > 0:
            merged += (
                f"\n（注：用户本次附带了 {image_count} 张图片，但当前模型通道不支持图像识别，"
                "请先温柔回应文字并礼貌说明目前暂无法直接看清图片细节。）"
            )
        converted.append({**msg, "content": merged.strip()})
    return converted


def load_providers_from_env() -> list[ProviderEndpoint]:
    """从进程环境变量加载文本主备模型端点（不主动扫描磁盘私有文件）。

    支持环境变量：
    - 主模型（通义千问）：``BAIZE_LLM_PRIMARY_API_KEY`` / ``DASHSCOPE_API_KEY``
      Base URL：``BAIZE_LLM_PRIMARY_BASE_URL``（默认 DashScope 兼容模式）
      Model：``BAIZE_LLM_PRIMARY_MODEL``（默认 ``qwen-plus``）
    - 备模型（DeepSeek）：``BAIZE_LLM_BACKUP_API_KEY`` / ``DEEPSEEK_API_KEY``（兼容带空格别名 ``DEEPSEEK API KEY``）
      Base URL：``BAIZE_LLM_BACKUP_BASE_URL``（默认 ``https://api.deepseek.com/v1``）
      Model：``BAIZE_LLM_BACKUP_MODEL``（默认 ``deepseek-chat``）
    """
    providers: list[ProviderEndpoint] = []

    primary_key = _first_env("BAIZE_LLM_PRIMARY_API_KEY", "DASHSCOPE_API_KEY", "DASHSCOPE API KEY")
    if primary_key:
        model = _first_env("BAIZE_LLM_PRIMARY_MODEL") or "qwen-plus"
        providers.append(
            ProviderEndpoint(
                name="qwen-primary",
                base_url=(
                    _first_env("BAIZE_LLM_PRIMARY_BASE_URL")
                    or "https://dashscope.aliyuncs.com/compatible-mode/v1"
                ),
                api_key=primary_key,
                model=model,
                extra_body={"enable_thinking": False},
                supports_vision=("vl" in model.lower()),
            )
        )

    backup_key = _first_env("BAIZE_LLM_BACKUP_API_KEY", "DEEPSEEK_API_KEY", "DEEPSEEK API KEY")
    if backup_key:
        model = _first_env("BAIZE_LLM_BACKUP_MODEL") or "deepseek-chat"
        providers.append(
            ProviderEndpoint(
                name="deepseek-backup",
                base_url=(
                    _first_env("BAIZE_LLM_BACKUP_BASE_URL")
                    or "https://api.deepseek.com/v1"
                ),
                api_key=backup_key,
                model=model,
                extra_body=None,
                supports_vision=False,
            )
        )

    return providers


def load_vision_providers_from_env() -> list[ProviderEndpoint]:
    """从进程环境变量加载多模态视觉端点（优先独立视觉配置，其次复用 DashScope + qwen-vl-plus）。"""
    vision: list[ProviderEndpoint] = []

    explicit_key = _first_env("BAIZE_LLM_VISION_API_KEY")
    if explicit_key:
        vision.append(
            ProviderEndpoint(
                name="vision-explicit",
                base_url=(
                    _first_env("BAIZE_LLM_VISION_BASE_URL")
                    or "https://dashscope.aliyuncs.com/compatible-mode/v1"
                ),
                api_key=explicit_key,
                model=_first_env("BAIZE_LLM_VISION_MODEL") or "qwen-vl-plus",
                extra_body=None,
                supports_vision=True,
            )
        )
        return vision

    qwen_key = _first_env("BAIZE_LLM_PRIMARY_API_KEY", "DASHSCOPE_API_KEY", "DASHSCOPE API KEY")
    if qwen_key:
        vision.append(
            ProviderEndpoint(
                name="qwen-vision",
                base_url=(
                    _first_env("BAIZE_LLM_PRIMARY_BASE_URL")
                    or "https://dashscope.aliyuncs.com/compatible-mode/v1"
                ),
                api_key=qwen_key,
                model=_first_env("BAIZE_LLM_VISION_MODEL") or "qwen-vl-plus",
                extra_body=None,
                supports_vision=True,
            )
        )

    return vision


class AsyncLLMClient:
    """异步主备切换大模型客户端，支持流式文本、多模态视觉路由与严格 JSON 生成。"""

    def __init__(
        self,
        providers: list[ProviderEndpoint] | None = None,
        *,
        vision_providers: list[ProviderEndpoint] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._providers = providers if providers is not None else load_providers_from_env()
        self._vision_providers = (
            vision_providers
            if vision_providers is not None
            else (
                [p for p in providers if p.supports_vision]
                if providers is not None
                else load_vision_providers_from_env()
            )
        )
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return bool(self._providers)

    @property
    def has_vision(self) -> bool:
        return bool(self._vision_providers)

    @property
    def active_model_name(self) -> str:
        return self._providers[0].model if self._providers else "baize-offline-kernel"

    def _headers(self, endpoint: ProviderEndpoint) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {endpoint.api_key}",
            "Content-Type": "application/json",
        }

    def _build_body(
        self,
        endpoint: ProviderEndpoint,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None,
        max_tokens: int,
        stream: bool,
        json_object: bool,
    ) -> dict[str, Any]:
        safe_messages = messages if endpoint.supports_vision else _downgrade_multimodal_messages(messages)
        body: dict[str, Any] = {
            "model": endpoint.model,
            "messages": safe_messages,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if temperature is not None:
            body["temperature"] = temperature
        if json_object:
            body["response_format"] = {"type": "json_object"}
        if endpoint.extra_body:
            body.update(endpoint.extra_body)
        return body

    async def complete_json(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = 0.2,
        max_tokens: int = 1500,
        timeout_seconds: float = 25.0,
        require_vision: bool = False,
    ) -> tuple[dict[str, Any], str]:
        """调用主备模型返回严格 JSON 对象，返回 ``(parsed_dict, model_used)``。"""
        providers = self._vision_providers if require_vision else self._providers
        if not providers:
            raise LLMError("llm_failed", "未配置任何大模型 API Key", retryable=False)

        last_err: LLMError | None = None
        secrets = tuple(p.api_key for p in providers)

        for endpoint in providers:
            url = endpoint.base_url.rstrip("/") + "/chat/completions"
            body = self._build_body(
                endpoint,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=False,
                json_object=True,
            )
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(timeout_seconds, connect=min(10.0, timeout_seconds)),
                    transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    resp = await client.post(url, headers=self._headers(endpoint), json=body)
                if resp.status_code != 200:
                    last_err = LLMError(
                        "llm_failed",
                        f"{endpoint.name} HTTP {resp.status_code}",
                        retryable=resp.status_code >= 500 or resp.status_code == 429,
                    )
                    continue
                payload = resp.json()
                choices = payload.get("choices") or []
                if not choices:
                    last_err = LLMError("invalid_output", f"{endpoint.name} 空 choices", retryable=True)
                    continue
                content = (choices[0].get("message") or {}).get("content")
                if not isinstance(content, str) or not content.strip():
                    last_err = LLMError("invalid_output", f"{endpoint.name} 空回复", retryable=True)
                    continue
                parsed = parse_strict_json(redact_secrets(content, secrets))
                actual_model = str(payload.get("model") or endpoint.model)
                return parsed, actual_model
            except httpx.TimeoutException:
                last_err = LLMError("wf_timeout", f"{endpoint.name} 请求超时", retryable=True)
                continue
            except LLMError as exc:
                last_err = exc
                continue
            except Exception as exc:
                safe_msg = redact_secrets(type(exc).__name__, secrets)
                last_err = LLMError("llm_failed", f"{endpoint.name} 调用失败: {safe_msg}", retryable=True)
                continue

        raise last_err or LLMError("llm_failed", "所有模型端点均调用失败", retryable=True)

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.4,
        max_tokens: int = 1024,
        first_token_timeout: float = 10.0,
        total_timeout: float = 30.0,
        require_vision: bool = False,
    ) -> AsyncIterator[tuple[str, str]]:
        """流式调用主备模型，逐片产出 ``(delta_text, model_name)``。

        - ``require_vision=True`` 时优先路由到视觉端点（失败则回退到常规文本端点并降级图片块）；
        - 仅在尚未产出任何 token 时允许自动切换备模型；已产出后中途断连立即抛错防拼串。
        """
        candidates: list[ProviderEndpoint] = []
        if require_vision and self._vision_providers:
            seen_keys: set[tuple[str, str]] = set()
            for ep in [*self._vision_providers, *self._providers]:
                sig = (ep.base_url, ep.model)
                if sig not in seen_keys:
                    seen_keys.add(sig)
                    candidates.append(ep)
        else:
            candidates = list(self._providers)

        if not candidates:
            raise LLMError("llm_failed", "未配置任何大模型 API Key", retryable=False)

        last_err: LLMError | None = None
        secrets = tuple(p.api_key for p in candidates)

        for endpoint in candidates:
            url = endpoint.base_url.rstrip("/") + "/chat/completions"
            body = self._build_body(
                endpoint,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
                json_object=False,
            )
            emitted_any = False
            loop = asyncio.get_running_loop()
            started = loop.time()

            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(total_timeout, connect=min(first_token_timeout, total_timeout)),
                    transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    async with client.stream(
                        "POST", url, headers=self._headers(endpoint), json=body
                    ) as resp:
                        if resp.status_code != 200:
                            last_err = LLMError(
                                "llm_failed",
                                f"{endpoint.name} 流式 HTTP {resp.status_code}",
                                retryable=resp.status_code >= 500 or resp.status_code == 429,
                            )
                            continue

                        line_iter = resp.aiter_lines()
                        while True:
                            elapsed = loop.time() - started
                            remaining_total = total_timeout - elapsed
                            if remaining_total <= 0:
                                raise LLMError("wf_timeout", f"{endpoint.name} 总耗时超时", retryable=not emitted_any)

                            wait_limit = (
                                min(first_token_timeout - elapsed, remaining_total)
                                if not emitted_any
                                else remaining_total
                            )
                            if wait_limit <= 0:
                                raise LLMError("wf_timeout", f"{endpoint.name} 首字超时", retryable=True)

                            try:
                                line = await asyncio.wait_for(line_iter.__anext__(), timeout=wait_limit)
                            except StopAsyncIteration:
                                break
                            except asyncio.TimeoutError as exc:
                                raise LLMError(
                                    "wf_timeout",
                                    f"{endpoint.name} {'首字' if not emitted_any else '流式'}超时",
                                    retryable=not emitted_any,
                                ) from exc

                            stripped = line.strip()
                            if not stripped or stripped.startswith(":"):
                                continue
                            if stripped.startswith("data:"):
                                data_str = stripped[5:].strip()
                                if data_str == "[DONE]":
                                    break
                                try:
                                    chunk_obj = json.loads(data_str)
                                except json.JSONDecodeError:
                                    continue
                                choices = chunk_obj.get("choices") or []
                                if not choices:
                                    continue
                                delta = (choices[0].get("delta") or {}).get("content")
                                if isinstance(delta, str) and delta:
                                    emitted_any = True
                                    actual_model = str(chunk_obj.get("model") or endpoint.model)
                                    yield redact_secrets(delta, secrets), actual_model

                if emitted_any:
                    return
                last_err = LLMError("invalid_output", f"{endpoint.name} 流式未产出文本", retryable=True)
            except LLMError as exc:
                if emitted_any:
                    raise
                last_err = exc
                continue
            except httpx.TimeoutException as exc:
                err = LLMError("wf_timeout", f"{endpoint.name} 流式超时", retryable=not emitted_any)
                if emitted_any:
                    raise err from exc
                last_err = err
                continue
            except Exception as exc:
                err = LLMError(
                    "llm_failed",
                    f"{endpoint.name} 流式异常: {redact_secrets(type(exc).__name__, secrets)}",
                    retryable=not emitted_any,
                )
                if emitted_any:
                    raise err from exc
                last_err = err
                continue

        raise last_err or LLMError("llm_failed", "所有流式模型端点均失败", retryable=True)
