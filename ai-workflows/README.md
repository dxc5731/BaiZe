# AI Workflows（占位）

本目录预留给独立 AI 工作流服务。

当前阶段，对话工作流骨架放在 `backend/app/workflows/` 中，由 FastAPI 直接调用，避免三人早期多开一个服务增加联调成本。

后续如果需要独立部署，可在本目录建立：
- `llm_client.py`：模型抽象与降级
- `conversation_workflow.py`：对话理解与回复
- `star_archive_workflow.py`：凝星归档
- `prompts/`：中文 Prompt 模板

迁移时保持 `backend` 通过稳定的内部接口调用，不直接耦合模型实现。
