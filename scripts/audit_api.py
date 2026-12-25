"""API 一致性静态审计（不连接数据库、不发真实请求）。

检查项：
1. 所有 HTTP（APIRoute）路径必须以 /api/v1 或 /health 开头；
2. 不能出现 /api/v1/api/v1、双斜杠、空路径；
3. /api/v1 业务路由必须声明 response_model，或返回 ApiResponse / StreamingResponse（SSE）；
4. WebSocket 路由单独列出，不参与 REST 检查。

用法：
    python scripts/audit_api.py
"""

import inspect
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from fastapi.routing import APIRoute  # noqa: E402
from starlette.routing import Mount, WebSocketRoute  # noqa: E402


def _is_allowed_path(path: str) -> bool:
    return path.startswith("/api/v1") or path == "/health"


def _is_sse_route(route: APIRoute) -> bool:
    """POST /sessions/{id}/messages 为 SSE 流式接口，不返回 ApiResponse。"""
    return "POST" in getattr(route, "methods", set()) and route.path.endswith("/messages")


def _has_response_contract(route: APIRoute) -> bool:
    if route.path == "/health" or _is_sse_route(route):
        return True
    if route.response_model is not None:
        return True
    try:
        annotation = inspect.signature(route.endpoint).return_annotation
    except (TypeError, ValueError):
        return False
    text = str(annotation)
    return "ApiResponse" in text or "StreamingResponse" in text or "EventSourceResponse" in text


def main() -> int:
    # 避免导入时启动后台任务
    os.environ.setdefault("REMINDER_SCHEDULER_ENABLED", "false")
    os.environ.setdefault("SESSION_GUARD_ENABLED", "false")

    from app.main import app  # noqa: E402

    api_routes: list[APIRoute] = []
    ws_routes: list[WebSocketRoute] = []
    other_routes: list[object] = []

    for route in app.routes:
        if isinstance(route, WebSocketRoute):
            ws_routes.append(route)
        elif isinstance(route, APIRoute):
            api_routes.append(route)
        else:
            other_routes.append(route)

    critical: list[str] = []

    # 1. 路径前缀
    bad_prefix = [r.path for r in api_routes if not _is_allowed_path(r.path)]
    if bad_prefix:
        critical.append(f"HTTP 路径前缀非法：{bad_prefix}")
        print(f"[FAIL] 路径前缀：{bad_prefix}")
    else:
        print(f"[PASS] 路径前缀：{len(api_routes)} 条 HTTP 路由均以 /api/v1 或 /health 开头")

    # 2. 空路径 / 双斜杠 / 嵌套前缀
    path_problems: list[str] = []
    for route in api_routes:
        path = route.path
        if not path:
            path_problems.append("空路径")
        elif "//" in path:
            path_problems.append(f"双斜杠：{path}")
        elif "/api/v1/api/v1" in path:
            path_problems.append(f"嵌套前缀：{path}")
    if path_problems:
        critical.append(f"路径格式问题：{path_problems}")
        print(f"[FAIL] 路径格式：{path_problems}")
    else:
        print("[PASS] 路径格式：无空路径、无双斜杠、无嵌套 /api/v1")

    # 3. response_model / ApiResponse
    missing = [
        f"{sorted(route.methods)} {route.path}"
        for route in api_routes
        if not _has_response_contract(route)
    ]
    if missing:
        critical.append(f"缺少响应契约：{missing}")
        print(f"[FAIL] 响应契约：{missing}")
    else:
        print("[PASS] 响应契约：/api/v1 业务路由均声明 response_model 或返回 ApiResponse（SSE 例外）")
        sse = [f"{route.path}" for route in api_routes if _is_sse_route(route)]
        if sse:
            print(f"[INFO] SSE 流式接口（不要求 response_model）：{', '.join(sse)}")

    # 4. WebSocket 单独列出
    if ws_routes:
        print(f"[INFO] WebSocket 路由 {len(ws_routes)} 条（不参与 REST 检查）：")
        for route in ws_routes:
            print(f"       - {route.path}")
    else:
        print("[INFO] 未发现 WebSocket 路由")

    if other_routes:
        names = []
        for route in other_routes:
            path = getattr(route, "path", None) or getattr(route, "name", "?")
            kind = "Mount" if isinstance(route, Mount) else type(route).__name__
            names.append(f"{kind}:{path}")
        print(f"[INFO] 非 API 路由 {len(names)} 条（文档 / 静态资源等）：{', '.join(names)}")

    print("")
    if critical:
        print(f"AUDIT FAILED：critical={len(critical)}")
        for item in critical:
            print(f"  - {item}")
        return 1

    print(f"AUDIT PASSED：critical=0，HTTP={len(api_routes)}，WS={len(ws_routes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
