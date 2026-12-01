"""P0-3 工作流编排（WF1 最小对接）冒烟脚本。

覆盖：
1. 建会话 -> 发消息，SSE 事件序列为
   message_start -> 单个 text_delta -> response_meta -> message_end；
2. 校验正文来自 orchestrator（等于 ConversationWorkflow.mock_reply）；
3. 校验助手消息已落库，且正文与 SSE 拼装一致；
4. 编排层内部异常时仍以 text_delta + response_meta 兜底，不中断序列。

用法（先执行 alembic upgrade head）：
    python scripts/smoke_workflow_orchestrator.py
"""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PORT = 8040
BASE = f"http://127.0.0.1:{PORT}"

# 允许直接导入 B 侧工作流与 A 侧编排层做断言（只读使用，不修改）
sys.path.insert(0, str(BACKEND))
from app.services.workflow_orchestrator import WorkflowOrchestrator  # noqa: E402
from app.workflows.conversation_workflow import ConversationWorkflow  # noqa: E402


def log(message: str) -> None:
    print(message, flush=True)


def server_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["REMINDER_SCHEDULER_ENABLED"] = "false"
    env["SESSION_GUARD_ENABLED"] = "false"
    return env


def start_server() -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(BACKEND),
        env=server_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()
    for _ in range(60):
        try:
            if httpx.get(BASE + "/health", timeout=1).status_code == 200:
                return proc
        except Exception:
            pass
        time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("服务未能在预期时间内启动")


def stop_process(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    proc.terminate()
    try:
        proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()


def register() -> dict:
    phone = f"132{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def create_session(headers: dict) -> str:
    resp = httpx.post(BASE + "/api/v1/sessions/", json={"source": "app"}, headers=headers)
    resp.raise_for_status()
    return resp.json()["data"]["id"]


def collect_sse(session_id: str, content: str, headers: dict) -> list[dict]:
    events: list[dict] = []
    event_name: str | None = None
    data_lines: list[str] = []
    with httpx.stream(
        "POST",
        f"{BASE}/api/v1/sessions/{session_id}/messages",
        json={"content": content},
        headers=headers,
        timeout=30,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if line == "":
                if event_name is not None:
                    payload = json.loads("".join(data_lines)) if data_lines else None
                    events.append({"event": event_name, "data": payload})
                event_name, data_lines = None, []
                continue
            if line.startswith("event:"):
                event_name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:"):].strip())
    if event_name is not None:
        payload = json.loads("".join(data_lines)) if data_lines else None
        events.append({"event": event_name, "data": payload})
    return events


def check_fallback() -> str:
    """编排层内部异常时，仍产出兜底 text_delta + response_meta。"""

    class Boom:
        async def generate(self, user_text, history=None):
            raise RuntimeError("smoke boom")

    async def run() -> list[dict]:
        items = []
        orchestrator = WorkflowOrchestrator(Boom())
        async for item in orchestrator.stream_reply(None, "测试兜底", []):
            items.append(item)
        return items

    import asyncio

    items = asyncio.run(run())
    names = [item["event"] for item in items]
    if names != ["text_delta", "response_meta"]:
        raise AssertionError(f"兜底事件序列异常：{names}")
    text = items[0]["data"].get("text") or ""
    if not text:
        raise AssertionError("兜底 text_delta 缺少文本")
    meta = items[1]["data"]
    if meta.get("expression") != "calm" or "action_card_id" not in meta:
        raise AssertionError(f"兜底 response_meta 字段异常：{meta}")
    return text


def main() -> int:
    server = None
    try:
        server = start_server()
        log("PASS 服务启动")
        headers = register()
        session_id = create_session(headers)
        log("PASS 注册用户并创建会话")

        content = "最近总是睡不好，白天也没精神"
        expected = ConversationWorkflow().mock_reply(content)

        events = collect_sse(session_id, content, headers)
        names = [event["event"] for event in events]
        expected_names = ["message_start", "text_delta", "response_meta", "message_end"]
        if names != expected_names:
            raise AssertionError(f"SSE 事件序列异常：{names}")
        log(f"PASS SSE 事件序列：{' -> '.join(names)}")

        start = events[0]["data"]
        if not start.get("assistant_message_id"):
            raise AssertionError(f"message_start 缺少 assistant_message_id：{start}")
        assistant_id = start["assistant_message_id"]

        text = events[1]["data"].get("text")
        if text != expected:
            raise AssertionError(f"text_delta 正文未来自 orchestrator：{text!r} != {expected!r}")
        log("PASS 正文来自 orchestrator（与 ConversationWorkflow.mock_reply 一致）")

        meta = events[2]["data"]
        if meta.get("expression") != "calm" or "action_card_id" not in meta:
            raise AssertionError(f"response_meta 字段异常：{meta}")
        log("PASS response_meta 含 expression / action_card_id")

        end = events[3]["data"]
        if end.get("assistant_message_id") != assistant_id:
            raise AssertionError(f"message_end 的 assistant_message_id 不一致：{end}")
        log("PASS message_end 的 assistant_message_id 与 message_start 一致")

        resp = httpx.get(f"{BASE}/api/v1/sessions/{session_id}/messages", headers=headers)
        resp.raise_for_status()
        messages = resp.json()["data"]
        roles = [m["role"] for m in messages]
        if roles != ["user", "assistant"]:
            raise AssertionError(f"消息落库顺序异常：{roles}")
        if messages[0]["content"] != content:
            raise AssertionError(f"用户消息内容异常：{messages[0]['content']!r}")
        if messages[1]["content"] != text:
            raise AssertionError(f"助手消息未落库或正文不一致：{messages[1]['content']!r}")
        if messages[1]["id"] != assistant_id:
            raise AssertionError(f"助手消息 id 与 SSE 不一致：{messages[1]['id']} != {assistant_id}")
        log("PASS 用户 / 助手消息均已落库，助手正文与 SSE 一致")

        fallback_text = check_fallback()
        log(f"PASS 编排异常兜底：text_delta + response_meta（{fallback_text!r}）")

        log("ALL WORKFLOW ORCHESTRATOR SMOKE PASSED")
        return 0
    finally:
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
