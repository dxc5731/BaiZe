# BaiZe Backend（骨架）

Python + FastAPI 单体模块化后端骨架。当前提供：
- 健康检查
- JWT 注册 / 登录
- 会话创建 / 当前会话 / 关闭凝星
- 消息保存与 Mock SSE 流式回复
- 星列表 / 详情 / 修改

## A 侧交付状态（2026-12-01）

A 侧（后端 / 设备网关）功能已基本完成，进入 B/C 联调阶段：

- **已完成**：认证、会话与消息（Mock SSE）、星域检索/归档/重评、记忆、配置、设备配对与详情、设备 WS、App WS、提醒调度、五音伴眠、每日灵签、认主底库、动作卡种子导入、12 分钟孤儿会话巡检、Docker Compose 部署、9 个冒烟脚本与 OpenAPI 导出；
- **已知限制**：
  - 对话回复为 Mock SSE，WF1 真实生成待 B 接入；
  - WF2 凝星 / WF3 画像未接，关闭会话仅本地简化落星；
  - 动作卡种子目录 `ai-workflows/seeds/actions` 待 B 提供，缺失时 no-op；
  - WS 连接表与 pending 指令在进程内，仅支持单 worker；
  - 设备未配置设备级密钥时回退 `DEVICE_SERVICE_KEY`，仅本地开发；
  - 设备离线时下行指令不补发，强提醒靠 App `reminder.timeout` 兜底。

配套文档：
- [`docs/api/a-handoff.md`](../docs/api/a-handoff.md)：完成清单、限制、待 B 项、C 端联调顺序；
- [`docs/api/websocket-events.md`](../docs/api/websocket-events.md)：App WS 与设备 WS 契约；
- [`docs/api/workflow-contract-proposal.md`](../docs/api/workflow-contract-proposal.md)：给 B 的工作流契约提案（待确认）；
- [`docs/api/openapi.json`](../docs/api/openapi.json)：由 `scripts/export_openapi.py` 生成。

### 封板 QA（2026-12-01）

```bash
python scripts/audit_api.py      # API 一致性审计：路径前缀 / 响应契约 / WS 单列
python scripts/smoke_all.py      # 全量冒烟：9 个脚本串行
python scripts/export_openapi.py # 刷新 docs/api/openapi.json
```

- 审计结果：`critical=0`，HTTP 42 条、WS 2 条；`POST /sessions/{id}/messages` 作为 SSE 豁免 `response_model`；
- 冒烟结果：9/9 PASS；`smoke_seed_loader.py` 结束后自动清理测试 code，`smoke_all.py` 跑前 / 跑后也会清理，冒烟后 `action_cards` 仅剩演示数据 3 行；
- 演示数据：`seed_demo.py` 连续执行两次均为 `actions=0`，`action_cards` 总量稳定。

## 本地启动（SQLite）

```bash
cd backend
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt

# 先应用迁移（默认 auto_create_tables=false）
python -m alembic upgrade head

# 启动
uvicorn app.main:app --reload --port 8000
```

数据库默认 `sqlite+aiosqlite:///./baize.db`，可通过 `backend/.env` 覆盖，配置项示例见 `.env.example`。

## Docker Compose 部署（PostgreSQL）

### 全新容器首次启动

在仓库根目录执行（无需预装 Python 依赖，全部在容器内完成）：

```bash
# 1. 准备生产密钥（可选：也可写入根目录 .env，compose 会自动读取）
export JWT_SECRET="<随机长字符串>"
export DEVICE_SERVICE_KEY="<随机长字符串>"
export DEVICE_PROVISION_KEY="<随机长字符串>"

# 2. 构建并启动（db 健康检查通过后启动 backend，backend 启动时自动跑迁移）
docker compose up -d --build

# 3. 确认健康
docker compose ps                       # backend 应为 healthy
curl http://localhost:8000/health       # {"status":"ok"}
```

全新容器启动时 backend 的 CMD 会先执行 `python -m alembic upgrade head`（自动建全部表），再启动 `uvicorn`，无需手动迁移。

查看状态与日志：

```bash
docker compose ps
docker compose logs -f backend
```

### 容器外对 PostgreSQL 执行迁移（可选）

已有 PostgreSQL 实例、不用 compose 的 `db` 服务时，在宿主机直接迁移：

```bash
cd backend
pip install -r requirements.txt

# 指向目标 PG（与容器内 DATABASE_URL 等价，注意主机名/端口按实际改）
export DATABASE_URL="postgresql+asyncpg://baize:<密码>@<主机>:5432/baize"   # Windows PowerShell: $env:DATABASE_URL="..."

python -m alembic upgrade head   # 应用全部迁移
python -m alembic current        # 确认已到 head
```

在运行中的容器内补迁移：

```bash
docker compose exec backend python -m alembic upgrade head
```

部署就绪自检（依赖 / 关键环境变量 / alembic head / `/health`，只读不做迁移）：

```bash
python scripts/smoke_deploy_ready.py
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

## 健康检查

```bash
curl http://localhost:8000/health
```

返回 `{"status":"ok"}`。Docker Compose 中 backend 的 healthcheck 使用同一路径。

## API 索引

统一前缀 `/api/v1`，响应统一为 `{code, data, msg}`（SSE / WS 除外）。

| 模块 | 端点 |
| --- | --- |
| 认证 | `POST /auth/register`、`POST /auth/login` |
| 会话 | `POST /sessions/`、`GET /sessions/current`、`POST /sessions/{id}/close` |
| 消息 | `POST /sessions/{id}/messages`（SSE）、`GET /sessions/{id}/messages` |
| 星域 | `GET /stars`、`GET /stars/{id}`、`PATCH /stars/{id}`、`DELETE /stars/{id}`、`GET /stars/{id}/reviews`、`POST /stars/{id}/reviews`、`POST /stars/{id}/continue` |
| 记忆 | `GET/POST /memories`、`PATCH/DELETE /memories/{id}` |
| 配置 | `GET/PUT /configs` |
| 设备 | `GET /devices`、`POST /devices/provision`、`POST /devices/bind`、`GET /devices/{device_id}`、`PUT /devices/{device_id}/primary-user`、`POST /devices/{device_id}/unbind`、`GET /devices/{device_id}/recognition-base` |
| 设备指令 | `POST /device-commands/{device_id}`、`GET /devices/{device_id}/online` |
| 提醒 | `GET/POST /reminders`、`PATCH /reminders/{id}`、`PATCH /reminders/{id}/status`、`POST /reminders/{id}/cancel`、`POST /reminders/care-plan`、`POST /reminders/{id}/ack` |
| 灵签 | `GET /fortunes/today` |
| 报告 | `POST /reports`、`GET /reports`、`GET /reports/{id}` |
| 样本 | `GET/PUT /users/me/samples` |
| 动作卡 | `GET /actions`、`POST /actions/{id}/feedback` |
| 五音 | `GET /audio/tracks`、`POST /devices/{device_id}/audio` |
| 上传 | `POST /uploads`、受控访问 `GET /static/{kind}/{filename}`（所有者 JWT 或绑定设备凭证） |
| 设备 WS | `WS /api/v1/device/ws?device_id=&device_key=` |
| App WS | `WS /api/v1/app/ws?token=` |

WebSocket 消息字段保持 `type / command_id / expires_at / payload`，SSE 事件字段不变。

## 冒烟与 OpenAPI 导出

```bash
# 全量冒烟：串行执行 scripts/smoke_*.py，自动设置 PYTHONPATH=backend
python scripts/smoke_all.py

# 导出 OpenAPI（供 B/C 对接）
python scripts/export_openapi.py
# 输出：docs/api/openapi.json（ensure_ascii=False, indent=2）
```

`smoke_all.py` 任一脚本失败即整体返回非 0，并打印失败脚本名与输出。

### 演示数据

```bash
# 先执行 python -m alembic upgrade head
python scripts/seed_demo.py
```

幂等创建演示用户、演示设备 + 绑定、UserConfig、3 颗星、2 条提醒与 3 张动作卡；重复执行不会产生重复数据。运行后输出：

- 演示手机号 `13800000000` / 密码 `demo1234`
- 可用 JWT
- 硬件 `device_id`（`demo-desk-001`）与演示设备 key（仅演示用，禁止用于生产）

## 对外试用联调环境

```bash
# 全新环境启动（postgres + backend；backend 启动前自动执行 alembic upgrade head）
docker compose up -d
docker compose ps
docker compose logs -f backend

# 或本地 SQLite 启动
python -m alembic upgrade head
python scripts/seed_demo.py
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

- 后端端口：`8000`；HTTP 基础路径：`http://<host>:8000/api/v1`；健康检查：`GET /health`。
- 设备 WSS：`ws://<host>:8000/api/v1/device/ws?device_id=<硬件 device_id>&device_key=<设备 key>`。
- App WSS：`ws://<host>:8000/api/v1/app/ws?token=<JWT>`（连接后先收到 `app.ready`）。
- 设备连接后发送 `device.hello`，服务端回一条待机 `command.display`，即可用 `scripts/mock_desk_device.py` 联调。
- **桌搭主理人切换**：`PUT /api/v1/devices/{device_id}/primary-user`，body `{"user_id": "<目标成员 user_id>"}`。权限语义：调用方必须是该设备已绑定成员（否则 403），目标用户也必须已绑定该设备（否则 400）；任意成员都可切给自己或另一名成员。成功后 `GET /devices/{device_id}` 的 `default_user_id` 与 `is_primary` 反映最新主理人（`is_primary` 相对当前调用者），并向全部绑定用户 App WS 推送 `device.primary_changed`。
- **C 端约定**：洞天展示主理人时以 `GET /devices/{device_id}` 返回的顶层 `default_user_id` / `is_primary` 为准（`device.default_user_id` 仍保留兼容）；收到 `device.primary_changed` 后按需刷新成员状态。
- **P1 接口联调清单**：`GET /fortunes/today`（WF5 每日灵签）、`POST /reports` + `GET /reports/{id}`（WF6 双风格报告）、`POST /reminders/care-plan`（WF4 关怀计划）。
- 环境变量模板见 `backend/.env.example`：`DATABASE_URL`、`SECRET_KEY`（等价 `JWT_SECRET`）、`DEVICE_SERVICE_KEY`、`REMINDER_SCHEDULER_ENABLED`、`ACTION_SEED_DIR` 等。
- **TLS 说明**：本仓库只提供明文 `ws://`/`http://` 开发联调；对外试用生产环境需在 nginx/Caddy 等反向代理终止 TLS，客户端使用 `wss://`/`https://`。

## 生产安全

- 生产环境必须覆盖默认密钥：`SECRET_KEY`（或 `JWT_SECRET`）、`DEVICE_SERVICE_KEY`、`DEVICE_PROVISION_KEY`，以及 PostgreSQL 账号密码，不得沿用 `dev-*-change-me` 默认值；
- 上传附件按 `uploaded_files.user_id` 隔离：`GET /static/{kind}/{filename}` 仅附件所有者本人或其绑定设备可读；其他账号 403，未携带凭证 404；
- **生产必须覆盖的上传目录配置**：compose 中 `./backend/uploads:/app/uploads` 为宿主机相对路径，生产应改为持久卷或绝对路径（如 `/data/baize/uploads:/app/uploads`），并保证目录对容器内非 root 用户 `app` 可写（`chown` 或命名卷）；重建容器时上传文件不应丢失；
- `recognition-base` 在设备未配置 `device_key_hash` 时会回退 `DEVICE_SERVICE_KEY`，该回退仅用于本地开发；
- Docker 镜像以非 root 用户 `app` 运行，启动时仍会执行 `alembic upgrade head`；`/app/uploads` 已由 `app` 用户持有，挂载宿主机目录时需保证可写；
- `ACTION_SEED_DIR` 在 compose 中固定为只读挂载的 `/app/ai-workflows/seeds/actions`。

## 后台任务

- 提醒调度器：`REMINDER_SCHEDULER_ENABLED`（默认 true），按 `REMINDER_SCAN_INTERVAL_SECONDS` 扫描待触发提醒；
- 硬件孤儿会话巡检：`SESSION_GUARD_ENABLED`（默认 true），按 `SESSION_GUARD_INTERVAL_SECONDS` 扫描，`source=device` 且最后活动（`updated_at`）超过 `DEVICE_SESSION_TIMEOUT_MINUTES`（默认 12 分钟）的 `active_draft` 会话会被直接闭合，不触发凝星，也不影响 App 会话。

## 数据服务接口

### 每日白泽灵签（按日缓存）

```bash
curl http://localhost:8000/api/v1/fortunes/today \
  -H "Authorization: Bearer <TOKEN>"
```

- 按东八区本地日期取当日缓存；每用户每天一支签，同一天重复请求返回同一支签；
- 无缓存时调用 B 侧 WF5（`FortuneWorkflow`）生成并落库，`source="baize-wf5"`；B 侧降级/异常时才回退内置离线签库，`source="fallback"`；
- 手机与桌搭读取同一条 `daily_fortunes` 缓存，保证同人同日同签。

### 认主底库样本同步

```bash
# App 上传 / 清空样本（URL 仅接受 /static/ 开头或 http(s)，长度 <= 255；显式 null 表示清空）
curl -X PUT http://localhost:8000/api/v1/users/me/samples \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"face_image_url":"/static/face/u1.jpg","voiceprint_url":"/static/voice/u1.wav"}'

# App 读取当前样本
curl http://localhost:8000/api/v1/users/me/samples \
  -H "Authorization: Bearer <TOKEN>"

# 设备拉取认主底库（设备鉴权，X-Device-Key 匹配该设备 device_key_hash；
# 设备未配置设备级密钥时回退 DEVICE_SERVICE_KEY，仅限本地开发）
curl http://localhost:8000/api/v1/devices/<DEVICE_ID>/recognition-base \
  -H "X-Device-Key: <device_key>"
```

`recognition-base` 返回该设备全部绑定用户中至少有一个样本的条目：
`[{user_id, face_image_url, voiceprint_url}]`。设备不存在返回 404，密钥错误返回 401。

附件 URL（`POST /uploads` 返回的 `/static/{kind}/{filename}`）需携带所有者 JWT，或设备侧
`X-Device-Id` + `X-Device-Key` 头（也可用同名 query 参数）访问；跨账号访问返回 403，未携带凭证返回 404。

### 五音伴眠遥控

```bash
# 列出内置 5 首五音曲目（JWT）
curl http://localhost:8000/api/v1/audio/tracks \
  -H "Authorization: Bearer <TOKEN>"

# 下发 play / stop（JWT，设备必须绑定当前用户）
curl -X POST http://localhost:8000/api/v1/devices/<DEVICE_ID>/audio \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"track_id":"wu-gong","action":"play","volume":70}'

curl -X POST http://localhost:8000/api/v1/devices/<DEVICE_ID>/audio \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"action":"stop"}'
```

- 曲目由后端内置，五音各一首（角/徵/宫/商/羽）；`audio_url` 先允许为 null，后续替换元数据；
- play 必须命中内置曲目，否则 400；stop 不需要 track_id；
- 通过 `device_gateway` 下发 `command.voice`，payload = `{action, track_id, volume, audio_url}`；
- 设备离线时返回 `{sent: false, command_id: null}`。

### 动作卡种子导入

后端启动时会扫描 `ACTION_SEED_DIR`（默认 `ai-workflows/seeds/actions`）下的所有 `*.json`：
- 每个文件支持单个对象或对象数组；
- 必填 `code` 与 `method`，其余字段（`state_label / timing / duration / contraindication / source_ref / category / risk_level`）可选；
- 按 `code` 幂等 upsert：存在则更新非空字段，不存在则插入；
- 单个文件 / 条目非法只 warning 跳过，目录不存在不报错；
- 导入失败不会导致应用启动异常。

本地快速导入测试：

```bash
# 临时建一个目录，放种子 JSON
mkdir -p /tmp/actions
# 把后端启动时的 ACTION_SEED_DIR 指过去（或直接在 ai-workflows/seeds/actions 放样例）
curl -X POST http://localhost:8000/api/v1/actions \
  -H "Authorization: Bearer <TOKEN>"
```

Docker Compose 已把仓库根的 `ai-workflows` 只读挂载到 `/app/ai-workflows`，容器内可直接消费。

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
