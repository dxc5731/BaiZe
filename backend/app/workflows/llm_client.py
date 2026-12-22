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
import base64
import ipaddress
import json
import os
import re
import sys
import weakref
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

_SECRET_PATTERN = re.compile(r"sk-[A-Za-z0-9_.-]{8,}")
_FENCE_PATTERN = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL | re.IGNORECASE)
_SHARED_HTTP_CLIENTS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = (
    weakref.WeakKeyDictionary()
)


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
    if isinstance(parsed, list) and len(parsed) == 1 and isinstance(parsed[0], dict):
        parsed = parsed[0]
    if not isinstance(parsed, dict):
        raise LLMError("invalid_output", "模型输出顶层必须为 JSON 对象", retryable=True)
    return parsed


def _first_env(*names: str) -> str:
    for name in names:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    return ""


def _model_supports_vision(model: str) -> bool:
    """判断模型是否原生支持多模态图像输入（覆盖 qwen4-max / qwen3.5 / qwen-vl / omni 等）。"""
    m = (model or "").strip().lower()
    return any(tag in m for tag in ("vl", "qwen4", "qwen3.5", "omni", "qvq", "vision"))


def _get_pooled_http_client(loop: asyncio.AbstractEventLoop) -> httpx.AsyncClient:
    """按事件循环复用长连接池（TLS Keep-Alive + 强制 IPv4 直连，规避校园网/热点 IPv6 大包 PMTU 黑洞与系统代理绕路）。"""
    client = _SHARED_HTTP_CLIENTS.get(loop)
    if client is None or client.is_closed:
        transport = httpx.AsyncHTTPTransport(
            local_address="0.0.0.0",
            retries=1,
            limits=httpx.Limits(max_keepalive_connections=8, max_connections=16, keepalive_expiry=90.0),
        )
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=8.0),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
        _SHARED_HTTP_CLIENTS[loop] = client
    return client


def _get_upload_root() -> Path:
    uploads_mod = sys.modules.get("app.api.v1.uploads")
    mod_root = getattr(uploads_mod, "UPLOAD_ROOT", None) if uploads_mod is not None else None
    if isinstance(mod_root, Path):
        return mod_root
    return Path(__file__).resolve().parents[2] / "uploads"


def _encode_local_static_image_url(raw_url: str) -> str | None:
    """将本地受控 /static/{kind}/{filename}（含 127.0.0.1 / 局域网 URL）转为 data:image/...;base64,... 内联传入云端大模型。"""
    url = (raw_url or "").strip()
    if not url:
        return None
    if url.startswith("data:"):
        return url

    parsed = urlsplit(url)
    static_path: str | None = None
    if not parsed.scheme and not parsed.netloc:
        if parsed.path.startswith("/static/"):
            static_path = parsed.path
        elif parsed.path.startswith("static/"):
            static_path = "/" + parsed.path
    elif parsed.scheme in {"http", "https"} and parsed.path.startswith("/static/"):
        host = (parsed.hostname or "").strip().lower()
        is_local = host in {"127.0.0.1", "localhost", "0.0.0.0", "::1"}
        if not is_local and host:
            try:
                ip_obj = ipaddress.ip_address(host)
                is_local = ip_obj.is_private or ip_obj.is_loopback
            except ValueError:
                is_local = False
        if is_local:
            static_path = parsed.path

    if static_path is None:
        return url

    rel = static_path[len("/static/") :].strip("/")
    parts = rel.split("/")
    if len(parts) != 2:
        return None
    kind, filename = parts
    if kind not in {"image", "report"} or Path(filename).name != filename:
        return None

    upload_root = _get_upload_root().resolve()
    candidate = (upload_root / kind / filename).resolve()
    try:
        candidate.relative_to(upload_root)
    except ValueError:
        return None
    if not candidate.is_file():
        return None

    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(candidate.suffix.lower(), "image/jpeg")
    b64 = base64.b64encode(candidate.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _resolve_local_image_urls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """发送云端视觉模型前，将消息中的本地 /static/... 图片自动替换为 Base64 Data URI（不改动数据库持久化记录）。"""
    resolved: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            resolved.append(msg)
            continue
        new_parts: list[dict[str, Any]] = []
        image_kept = 0
        text_parts: list[str] = []
        for part in content:
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            if ptype == "image_url":
                img_obj = part.get("image_url")
                raw_u = (
                    img_obj.get("url")
                    if isinstance(img_obj, dict)
                    else (img_obj if isinstance(img_obj, str) else "")
                )
                encoded = _encode_local_static_image_url(str(raw_u or ""))
                if encoded:
                    base_img = dict(img_obj) if isinstance(img_obj, dict) else {}
                    base_img["url"] = encoded
                    new_parts.append({**part, "image_url": base_img})
                    image_kept += 1
            else:
                new_parts.append(part)
                if ptype == "text" and isinstance(part.get("text"), str):
                    text_parts.append(part["text"])
        if image_kept > 0:
            resolved.append({**msg, "content": new_parts})
        else:
            merged_text = "\n".join(t for t in text_parts if t.strip()).strip()
            resolved.append({**msg, "content": merged_text})
    return resolved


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
                supports_vision=_model_supports_vision(model),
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
    """从进程环境变量加载多模态视觉端点（显式关闭 enable_thinking，防止 qwen4-max 等思考链拖慢实时首字延迟）。"""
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
                model=_first_env("BAIZE_LLM_VISION_MODEL") or "qwen4-max",
                extra_body={"enable_thinking": False},
                supports_vision=True,
            )
        )
        return vision

    qwen_key = _first_env("BAIZE_LLM_PRIMARY_API_KEY", "DASHSCOPE_API_KEY", "DASHSCOPE API KEY")
    if qwen_key:
        primary_model = _first_env("BAIZE_LLM_PRIMARY_MODEL")
        default_vision_model = (
            primary_model if (primary_model and _model_supports_vision(primary_model)) else "qwen-vl-plus"
        )
        vision.append(
            ProviderEndpoint(
                name="qwen-vision",
                base_url=(
                    _first_env("BAIZE_LLM_VISION_BASE_URL", "BAIZE_LLM_PRIMARY_BASE_URL")
                    or "https://dashscope.aliyuncs.com/compatible-mode/v1"
                ),
                api_key=qwen_key,
                model=_first_env("BAIZE_LLM_VISION_MODEL") or default_vision_model,
                extra_body={"enable_thinking": False},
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
        self._explicit_providers = providers
        self._explicit_vision_providers = vision_providers
        self._transport = transport

    @property
    def _providers(self) -> list[ProviderEndpoint]:
        if self._explicit_providers is not None:
            return self._explicit_providers
        return load_providers_from_env()

    @property
    def _vision_providers(self) -> list[ProviderEndpoint]:
        if self._explicit_vision_providers is not None:
            return self._explicit_vision_providers
        if self._explicit_providers is not None:
            return [p for p in self._explicit_providers if p.supports_vision]
        return load_vision_providers_from_env()

    @property
    def is_configured(self) -> bool:
        return bool(self._providers)

    @property
    def has_vision(self) -> bool:
        return bool(self._vision_providers)

    @property
    def active_model_name(self) -> str:
        providers = self._providers
        return providers[0].model if providers else "baize-offline-kernel"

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
        safe_messages = (
            _resolve_local_image_urls(messages)
            if endpoint.supports_vision
            else _downgrade_multimodal_messages(messages)
        )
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
        # 强制保障：凡通义千问 / DashScope 实时请求（尤其 qwen4-max）显式关闭深度思考，杜绝思考链首字延迟与额外 Token 消耗
        if "qwen" in endpoint.model.lower() or "dashscope" in endpoint.base_url.lower():
            body.setdefault("enable_thinking", False)
        return body

    async def complete_json(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = 0.2,
        max_tokens: int = 1500,
        timeout_seconds: float = 25.0,
    ) -> tuple[dict[str, Any], str]:
        """调用主备模型返回严格 JSON 对象，返回 ``(parsed_dict, model_used)``。"""
        providers = self._providers
        if not providers:
            raise LLMError("llm_failed", "未配置任何大模型 API Key", retryable=False)

        last_err: LLMError | None = None
        secrets = tuple(p.api_key for p in providers)
        loop = asyncio.get_running_loop()
        req_timeout = httpx.Timeout(timeout_seconds, connect=min(10.0, timeout_seconds))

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
                if self._transport is not None:
                    async with httpx.AsyncClient(
                        timeout=req_timeout,
                        transport=self._transport,
                        follow_redirects=False,
                    ) as client:
                        resp = await client.post(url, headers=self._headers(endpoint), json=body)
                else:
                    pooled = _get_pooled_http_client(loop)
                    resp = await pooled.post(
                        url, headers=self._headers(endpoint), json=body, timeout=req_timeout
                    )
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
            req_timeout = httpx.Timeout(total_timeout, connect=min(first_token_timeout, total_timeout))

            try:
                if self._transport is not None:
                    async with httpx.AsyncClient(
                        timeout=req_timeout,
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
                else:
                    pooled = _get_pooled_http_client(loop)
                    async with pooled.stream(
                        "POST", url, headers=self._headers(endpoint), json=body, timeout=req_timeout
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
