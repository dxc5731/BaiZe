# A 侧联调交付说明（后端 / 设备网关）

更新时间：2026-12-01
角色：后端 / 设备网关（A）
范围：BaiZe 后端全部已实现能力，供 B 侧工作流接入与 C 端 App 联调。

---

## 1. A 侧完成清单

| 模块 | 状态 | 关键接口 / 文件 |
| --- | --- | --- |
| 认证 | 完成 | `POST /auth/register`、`POST /auth/login`（JWT） |
| 会话与消息 | 完成（Mock SSE） | `POST /sessions/`、`GET /sessions/current`、`POST /sessions/{id}/close`、`POST/GET /sessions/{id}/messages` |
| 星域 | 完成 | 列表筛选/分页、详情、重评时间轴、收藏、星海归档、软删除、引星续谈 |
| 记忆 | 完成 | `GET/POST /memories`、`PATCH/DELETE /memories/{id}` |
| 配置 | 完成 | `GET/PUT /configs`，PUT 后经 App WS 推送 `config.updated` |
| 设备配对 | 完成 | `provision`（6 位配对码，10 分钟）→ `bind`（一次性返回设备级 key）→ `unbind` |
| 设备详情 | 完成 | 硬件 `device_id` 为对外标识，返回绑定用户与在线状态 |
| 设备 WS | 完成 | `/device/ws`，hello / sensor / transcription / ACK，三种 `command.*` |
| App WS | 完成 | `/app/ws`，`app.ready / poke / config.updated / reminder.timeout` |
| 提醒系统 | 完成 | CRUD、取消、调度器、免打扰、强提醒离线转 App |
| 五音伴眠 | 完成 | `GET /audio/tracks`、`POST /devices/{id}/audio`（`command.voice`） |
| 每日灵签 | 完成（离线兜底） | `GET /fortunes/today`，按日缓存，`source=fallback` |
| 认主底库 | 完成 | `GET/PUT /users/me/samples`、`GET /devices/{id}/recognition-base` |
| 动作卡 | 完成（种子导入） | `GET /actions`、`POST /actions/{id}/feedback`、启动扫描种子目录 |
| 会话巡检 | 完成 | 12 分钟 device 会话超时闭合，不触发凝星 |
| 部署 | 完成 | 根目录 `docker-compose.yml`、非 root Dockerfile、健康检查 |
| 质量 | 完成 | 9 个 smoke 脚本 + `smoke_all.py`，OpenAPI 导出 |

冒烟与导出：

```bash
python scripts/smoke_all.py        # 串行跑全部 smoke
python scripts/export_openapi.py   # docs/api/openapi.json
python scripts/seed_demo.py        # 幂等演示数据
```

---

## 2. 已知限制

1. **Mock SSE**：WF1 对话回复仍是占位文本，流式事件字段见 `docs/api/workflow-contract-proposal.md`，待 B 接入真实生成。
2. **WF2 / WF3 未接**：`POST /sessions/{id}/close` 目前只做本地闭合与简化落星，凝星结果与画像更新未调用 B 侧。
3. **动作卡种子待 B**：`ai-workflows/seeds/actions` 目录当前不存在或为空，导入器已就绪，目录缺失时 no-op。
4. **单 worker**：WS 连接表与 pending 指令均在进程内，多 worker 会互相不可见；生产需单 worker 或引入外部 pub/sub。
5. **全局设备 key 仅本地回退**：设备未配置 `device_key_hash` 时回退 `DEVICE_SERVICE_KEY`，仅限本地开发，生产必须完成设备级密钥绑定。
6. **指令不补发**：设备离线时 `command.*` 直接丢弃；强提醒靠 `reminder.timeout` 转 App 兜底。
7. **WF6 报告**：无表、无接口，仅契约提案。
8. **演示数据**：`seed_demo.py` 使用固定演示密码与固定设备 key，禁止用于生产。

---

## 3. 待 B 项

| 优先级 | 事项 | 依赖 |
| --- | --- | --- |
| P0 | 确认 WF1 流式事件字段与顺序（meta / text_delta / control_cmd / response_meta / error） | `docs/api/workflow-contract-proposal.md` |
| P0 | WF2 凝星结果字段与枚举（four_symbol / color / emotion_type / tags） | `stars` 模型 |
| P1 | WF3 画像更新白名单与覆盖策略 | `user_configs` / `memories` |
| P1 | WF4 动作卡种子 JSON（放到只读目录） | `seed_loader` |
| P2 | WF5 灵签生成与失败降级 | `daily_fortunes` |
| P2 | WF6 报告是否需要建表与接口 | 待定 |

所有契约遵循“字段只增不改”，确认后 A 侧再落实现。

---

## 4. C 端联调顺序（建议）

1. `GET /health` 确认服务可用；
2. `POST /api/v1/auth/register` → 拿 JWT；
3. `POST /api/v1/devices/provision`（设备侧，X-Provision-Key）→ 配对码；
4. `POST /api/v1/devices/bind`（App，JWT）→ 拿设备级 `device_key`；
5. `GET /api/v1/devices` / `GET /api/v1/devices/{device_id}` → 确认绑定与在线状态；
6. App WS 连接 `/api/v1/app/ws?token=` → 收到 `app.ready`；
7. 设备模拟器 `scripts/mock_desk_device.py` 上线 → 验证 hello / 下行 / ACK；
8. `POST /sessions/` + `POST /sessions/{id}/messages` → 观察 Mock SSE；
9. `GET /stars`、`PATCH /stars/{id}`、`GET /stars/{id}/reviews` → 星域筛选与重评；
10. `POST /reminders` → 到时观察设备 `command.display` 或 App `reminder.timeout`；
11. `PUT /configs` → 观察 App `config.updated`；
12. `GET /fortunes/today`、`GET/PUT /users/me/samples`；
13. `GET /audio/tracks` + `POST /devices/{id}/audio` → 观察 `command.voice`；
14. App 发 `poke` / 设备上送 `sensor.event poke` → 双向戳一戳。

一键演示数据：

```bash
python scripts/seed_demo.py
# 输出演示手机号、JWT、演示设备 hardware device_id 与演示设备 key
```

联调问题优先附：请求路径、时间戳、服务器日志片段、`command_id` / `request_id`。

---

## 5. 封板 QA 结果（2026-12-01）

A 侧功能已封板，QA 结论如下：

| 项目 | 命令 | 结果 |
| --- | --- | --- |
| API 一致性审计 | `python scripts/audit_api.py` | `AUDIT PASSED：critical=0，HTTP=42，WS=2` |
| 全量冒烟 | `python scripts/smoke_all.py` | 9 个脚本全部 PASS，总耗时 223.8s |
| OpenAPI 刷新 | `python scripts/export_openapi.py` | `docs/api/openapi.json`，33 条路径，123616 字节 |
| 演示数据 | `python scripts/seed_demo.py` ×2 | 两次均 `actions=0`，`action_cards` 总量稳定为 3 |

数据卫生：

- `smoke_seed_loader.py` 在 `try/finally` 中清理自身写入的固定测试 code（`AC-WARM-FOOT / AC-BREATHE / AC-STRETCH / AC-SKIP`），无论成功失败都会清理；
- `smoke_all.py` 通过 `smoke_seed_loader.cleanup_fixtures()`（内部使用 `AsyncSessionLocal`）在跑前 / 跑后各清理一次，不硬编码 SQLite 路径；
- 冒烟结束后 `action_cards` 仅剩演示数据 `DEMO-WATER / DEMO-BREATHE / DEMO-STRETCH` 3 行，无测试夹具残留；
- 审计中 `POST /sessions/{id}/messages`（SSE）作为流式接口豁免 `response_model` 检查，其余 `/api/v1` 路由均有响应契约。

本轮未发现需要修复的业务 bug；未改任何 REST/WS/SSE 行为与字段。
