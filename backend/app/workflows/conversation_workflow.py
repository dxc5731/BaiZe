from dataclasses import dataclass


@dataclass
class ConversationReply:
    text: str
    emotion: str = "calm"
    response_style: str = "listening"


class ConversationWorkflow:
    """对话工作流骨架。

    当前使用 Mock 实现，保证后端不依赖真实模型即可联调。
    后续接入 LLMClient 后，替换 mock_reply 即可。
    """

    def mock_reply(self, user_text: str) -> str:
        text = (user_text or "").strip()
        if not text:
            return "我在的，慢慢说，不着急。"
        return f"我听到了：{text}。这些感觉很真实，你想再跟我说说看吗？"

    async def generate(self, user_text: str, history: list[dict] | None = None) -> ConversationReply:
        return ConversationReply(text=self.mock_reply(user_text))
