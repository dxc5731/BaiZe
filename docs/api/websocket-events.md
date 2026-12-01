# WebSocket 事件契约（A 侧现状）

本文档描述 BaiZe 后端当前实际实现的两套 WebSocket 通道，字段与代码一致，供 App（C 端）与设备端联调使用。改动协议字段需双方确认。

- App WS：`/api/v1/app/ws`
- 设备 WS：`/api/v1/device/ws`
- 统一约定：文本帧，UTF-8 JSON 对象；服务端错误仅通过关闭码与日志体现（不另造事件）。

---

## 1. App 实时通道

### 1.1 连接

```
ws://<host>/api/v1/app/ws?token=<JWT>
```

- 也支持 `Authorization: Bearer <JWT>` 头；
- token 无效 / 缺失 / 对应用户不存在：服务端直接关闭，关闭码 `4401`，reason 为 `missing token` 或 `invalid token`；
- 同一用户允许多端连接，服务端按用户广播。

### 1.2 信封

```json
{ "type": "<event>", "payload": { } }
```

固定只使用以下 4 个事件，不新增其它类型：

| 事件 | 方向 | 说明 |
| --- | --- | --- |
| `app.ready` | 下行 | 握手成功 |
| `poke` | 双向 | App 与桌搭互相戳一戳 |
| `config.updated` | 下行 | 用户配置更新 |
| `reminder.timeout` | 下行 | 强提醒设备离线，转 App 兜底 |

### 1.3 下行事件与 payload

`app.ready`：

```json
{ "type": "app.ready", "payload": { "user_id": "b1f0..." } }
```

`config.updated`（PUT /api/v1/configs 成功后推送）：

```json
{
  "type": "config.updated",
  "payload": { "user_id": "b1f0...", "updated_at": "2026-12-01T08:30:00.123456+00:00" }
}
```

`reminder.timeout`（强提醒到时但设备离线，状态置 `timeout_pushed_app`）：

```json
{
  "type": "reminder.timeout",
  "payload": {
    "reminder_id": "9c62...",
    "text": "该喝水啦",
    "trigger_time": "2026-12-01T10:00:00+00:00"
  }
}
```

`poke`（设备上送 `sensor.event` 且 `sensor == "poke"` 时，推给该设备所有绑定用户）：

```json
{ "type": "poke", "payload": { "device_id": "mock-desk-001" } }
```

### 1.4 上行事件

仅支持 `poke`，`payload.device_id` 必须是硬件 `device_id`（不是数据库 UUID）：

```json
{ "type": "poke", "payload": { "device_id": "mock-desk-001" } }
```

服务端处理：

1. 校验设备存在且已绑定当前用户；
2. 通过设备网关下发 `command.display`，payload 为 `{ "state": "poke" }`；
3. 设备不存在 / 未绑定 / 离线：只记日志并忽略，不断开 App 连接；
4. 未知上行类型：记 warning 并忽略。

---

## 2. 设备（桌搭）实时通道

### 2.1 连接

```
ws://<host>/api/v1/device/ws?device_id=<硬件ID>&device_key=<设备密钥>
```

- `device_key` 也可放在 `X-Device-Key` 头；
- 鉴权优先级：
  1. 设备已配置 `device_key_hash`：`device_key` 的 sha256 必须匹配；
  2. 未配置 `device_key_hash`：回退环境变量 `DEVICE_SERVICE_KEY`，**仅限本地开发**；
- 关闭码：
  - `4401`：缺少 / 非法 device_key；
  - `4403`：设备不存在（`device not found`）或未绑定任何用户（`device not bound`）。

### 2.2 信封

下行必须包含 `command_id` 与 `expires_at`：

```json
{
  "type": "command.display",
  "command_id": "5a16...",
  "expires_at": "2026-12-01T08:31:25.795672+00:00",
  "payload": { }
}
```

上行允许 `command_id` 可选（`command_ack` 必带）。

### 2.3 上行事件

| type | payload | 说明 |
| --- | --- | --- |
| `device.hello` | `{ "firmware_version": "mock-0.1.0" }` | 握手；服务端随后下发一条待机 `command.display` |
| `sensor.event` | `{ "sensor": "light", "value": 320, "unit": "lux", "valid": true }` | 传感器上报；`sensor == "poke"` 时转发 `poke` 给绑定用户的 App |
| `transcription.text` | `{ "text": "今天有点累" }` | 语音转写文本，当前为 Mock 回复占位 |
| `command_ack` | `{ "command_id": "...", "status": "delivered" }` | 下行指令回执 |

`command_ack` 示例（`command_id` 放在顶层或 payload 内均可）：

```json
{
  "type": "command_ack",
  "command_id": "5a16...",
  "payload": { "command_id": "5a16...", "status": "delivered" }
}
```

### 2.4 下行事件

三种类型固定不变：`command.display` / `command.voice` / `command.light`。

`command.display`：

```json
{
  "type": "command.display",
  "command_id": "5a16...",
  "expires_at": "2026-12-01T08:31:25.795672+00:00",
  "payload": { "state": "idle", "text": "白泽已连线" }
}
```

`command.voice`（五音伴眠）：

```json
{
  "type": "command.voice",
  "command_id": "7d21...",
  "expires_at": "2026-12-01T08:31:25.795672+00:00",
  "payload": {
    "action": "play",
    "track_id": "wu-gong",
    "volume": 70,
    "audio_url": null
  }
}
```

`command.light`（当前仅预留，无业务入口）：

```json
{
  "type": "command.light",
  "command_id": "a9c3...",
  "expires_at": "2026-12-01T08:31:25.795672+00:00",
  "payload": { "state": "on", "brightness": 60 }
}
```

### 2.5 ACK、过期与重连

- **ACK 幂等**：设备收到任一 `command.*` 后用同一 `command_id` 回 `command_ack`；服务端从 pending 集合移除。重复 ACK、未知 id、已清理 id 只记 warning，不报错。
- **过期丢弃**：指令默认 TTL 30 秒，`expires_at` 为 UTC ISO8601；服务端在发送 / 计数时惰性清理过期项，过期后到达的 ACK 视为丢弃并返回 false。
- **重连退避**：建议设备端指数退避 `1s → 2s → 4s → 8s → 16s → 30s`（上限 30s）并加 0~30% 随机抖动；重连成功后重新发送 `device.hello`，服务端会补发待机展示指令。
- **无补发**：断线期间的下行指令不落库、不补发；需要可靠触达的业务（如强提醒）由服务端转 App `reminder.timeout` 兜底。

---

## 3. 部署限制（重要）

- 连接注册表与 pending 指令集合都在**进程内内存**；
- 当前只支持**单 worker** 部署（`uvicorn` 默认 1 个进程）。多 worker 时各进程连接表互相不可见，跨进程下发会 `sent=false`；
- 若未来横向扩容，需要引入 Redis 等外部 pub/sub，或按设备/用户做粘性路由；
- 进程重启会断开全部连接并清空 pending，客户端需按上述退避策略重连。

---

## 4. 关闭码速查

| 通道 | 关闭码 | 含义 |
| --- | --- | --- |
| App WS | 4401 | 缺少 token / token 无效 / 用户不存在 |
| 设备 WS | 4401 | 缺少或非法 device_key |
| 设备 WS | 4403 | 设备不存在或未绑定用户 |
