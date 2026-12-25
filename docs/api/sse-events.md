# 对话 SSE 事件契约（A 侧现状）

本文档描述 `POST /api/v1/sessions/{session_id}/messages` 实际下发的 SSE 事件，字段与当前代码一致。改动事件名或已有字段需双方确认；新增字段遵循“只增不改”。

- 接口：`POST /api/v1/sessions/{session_id}/messages`
- 鉴权：`Authorization: Bearer <JWT>`
- 响应：`text/event-stream`，每帧 `event: <name>\ndata: <json>\n\n`
- 编码：UTF-8，JSON 不转义中文

---

## 1. 事件顺序

当前实现（B 为非流式 `generate`，整段回复作为单个 `text_delta`）：

```
message_start -> text_delta -> response_meta -> message_end
```

契约预留（接入 B 真实流式后）：

```
message_start -> (text_delta | control_cmd)* -> response_meta -> message_end
message_start -> (text_delta | control_cmd)* -> error -> message_end
```

约束：

- `message_start` 必须最先，`message_end` 必须最后；
- `response_meta` 与 `error` 不会同时出现；
- 事件名固定为 `message_start / text_delta / response_meta / message_end / error`，不新增其它类型。

---

## 2. 字段

### 2.1 `message_start`

```json
{ "assistant_message_id": "b1f0c2e4-...." }
```

- `assistant_message_id` 为服务端预生成的助手消息 id；`message_end` 中的值必须与本事件一致。

### 2.2 `text_delta`

```json
{ "text": "我听到了：最近总是睡不好……" }
```

- 客户端按到达顺序拼接；
- 当前 B 非流式，故只下发一段；
- 不保证分句边界，空字符串可用于保活（当前实现不主动发空段）。

### 2.3 `response_meta`

```json
{
  "expression": "calm",
  "action_card_id": null,
  "action_card_code": null,
  "safety_intercepted": false,
  "degraded": false,
  "error_code": null,
  "side_effects": []
}
```

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `expression` | string | `calm` | 表情 / 情绪标签 |
| `action_card_id` | string \| null | `null` | 推荐动作卡 id |
| `action_card_code` | string \| null | `null` | 动作卡业务 code |
| `safety_intercepted` | bool | `false` | 是否被安全策略拦截 |
| `degraded` | bool | `false` | 是否降级生成 |
| `error_code` | string \| null | `null` | 降级 / 失败原因码 |
| `side_effects` | array | `[]` | 服务端副作用摘要（A 内部消费） |

- 编排层返回的额外字段原样透传；
- `response_meta` 在助手消息落库之后、`message_end` 之前下发。

### 2.4 `message_end`

```json
{ "assistant_message_id": "b1f0c2e4-...." }
```

- 表示本次流结束；客户端以此关闭“正在输入”状态。

### 2.5 `error`（契约预留）

```json
{ "code": "wf1_timeout", "message": "工作流超时", "retryable": true }
```

- `code` 为枚举字符串，`message` 面向日志 / 调试，`retryable` 表示是否可重试；
- 出现 `error` 时不落库助手消息（避免半截内容），随后仍发送 `message_end` 收尾；
- **当前实现**：B 生成抛错时由编排层捕获并改为兜底 `text_delta + response_meta`，不下发 `error`。`error` 仅在接入真实流式后按本节语义启用。

---

## 3. A 侧内部消费

### 3.1 `meta`（契约预留，不下发客户端）

B 若在流首发送 `meta`（`request_id` / `session_id` / `model` / `started_at`），A 仅在服务端消费：用于链路追踪与日志关联，不转发给 App 与设备。当前 A 不下发 `meta`。

### 3.2 `control_cmd`（契约预留，服务端执行）

B 的 `control_cmd` 由 A 校验并转成设备指令，**不进入 SSE 响应**：

1. A 检查 `command_type` 是否属于 `command.display / command.voice / command.light`，未知类型记 warning 并丢弃；
2. 校验目标设备已绑定当前用户且在线，离线时静默丢弃；
3. 通过设备网关下发，附带 `command_id` 与 `expires_at`（TTL 30 秒）；
4. 不新增 command 类型，不补发离线期间的指令。

### 3.3 `side_effects`

`response_meta.side_effects` 为 A 侧内部副作用摘要（如记忆更新、动作卡推荐等），只用于日志与后续落库，App 与设备不依赖其结构。

---

## 4. 与 REST 的关系

- 用户消息在流开始前已落库；助手消息在流结束时落库（当前实现为全部文本生成后一次性写入）；
- 流中断 / 抛错时，用户消息保留，助手消息按兜底文本落库（当前实现）；
- 历史上下文取自本会话最近 20 条消息，不含本次输入。
