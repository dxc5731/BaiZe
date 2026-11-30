# BaiZe Backend（骨架）

Python + FastAPI 单体模块化后端骨架。当前提供：
- 健康检查
- JWT 注册 / 登录
- 会话创建 / 当前会话 / 关闭凝星
- 消息保存与 Mock SSE 流式回复
- 星列表 / 详情 / 修改

## 运行

```bash
cd backend
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

默认使用 SQLite（`baize.db`），首次启动自动建表。使用 PostgreSQL 时参见 `.env.example`，或直接：

```bash
cd backend
docker compose up --build
```

## 数据库迁移（Alembic）

13 张核心表通过 Alembic 固化，不再依赖 `create_all`。

```bash
cd backend
pip install -r requirements.txt

# 生成新的迁移文件（模型变动后）
python -m alembic revision --autogenerate -m "describe your change"

# 应用迁移到本地数据库
python -m alembic upgrade head

# 查看当前迁移状态
python -m alembic current
```

默认 `auto_create_tables = False`，启动前需要先运行 `python -m alembic upgrade head`。如需本地快速兜底，可将 `.env` 中 `AUTO_CREATE_TABLES=true`。

## 冒烟测试

```bash
# 健康检查
curl http://localhost:8000/health

# 注册
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"phone":"13800000000","password":"123456","nickname":"小测试"}'

# 登录并取 token（把 <TOKEN> 换成返回的 token）
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"phone":"13800000000","password":"123456"}'

# 新建会话
curl -X POST http://localhost:8000/api/v1/sessions/ \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"source":"app"}'

# 发送消息，观察 SSE
curl -N -X POST http://localhost:8000/api/v1/sessions/<SESSION_ID>/messages \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"content":"最近睡不好，胸口有点闷"}'
```

## 结构

```text
app/
├─ main.py                    # FastAPI 入口、CORS、建表
├─ core/                      # 配置与安全
├─ api/v1/                    # auth / sessions / messages / stars
├─ models/base.py            # SQLAlchemy 模型
├─ schemas/                   # Pydantic 请求/响应
└─ workflows/                 # AI 工作流骨架（当前为 Mock）
```

## 说明

- 当前对话回复为 Mock，后续替换 `workflows/conversation_workflow.py` 接入真实 LLM。
- 开发期用 `create_all` 建表；正式环境改用 Alembic 迁移。
- 桌搭 WSS 网关尚未实现，见 `design/接口与数据/桌搭通信契约.md`。
