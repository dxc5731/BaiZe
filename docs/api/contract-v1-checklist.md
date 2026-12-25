# 契约 v1 落地清单（A 侧决策 / B 待补）

更新时间：2026-12-02
角色：后端 / 设备网关（A）
状态：A 侧无 B 精确契约依赖的准备已完成；WF1 仍走现有 Mock 编排，未切换 `ConversationWorkflow.stream`，未接 WF2 / WF3。

> 总原则：**字段只增不改**。A 侧新增字段一律带默认值；B 侧新增未知字段应被忽略而非报错。

---

## 1. A 侧已决策（4 项）

### A1. response_meta 字段冻结

`POST /api/v1/sessions/{session_id}/messages` 的 `response_meta` 固定包含以下字段，默认值如下：

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `expression` | string | `"calm"` | 表情 / 情绪标签 |
| `action_card_id` | string \| null | `null` | 推荐动作卡 id |
| `action_card_code` | string \| null | `null` | 动作卡业务 code |
| `safety_intercepted` | bool | `false` | 是否被安全策略拦截 |
| `degraded` | bool | `false` | 是否降级生成 |
| `error_code` | string \| null | `null` | 降级 / 失败原因码 |
| `side_effects` | array | `[]` | 服务端副作用摘要（A 内部消费） |

- 编排层返回的 `response_meta` 字段在此默认值之上**原样透传**（`update` 语义），不丢弃 B 的额外字段；
- 不改变 SSE 事件顺序与既有字段名。

### A2. close 响应加法字段

`POST /api/v1/sessions/{session_id}/close` 保留原有 `status` / `star_id`，新增：

| 字段 | 类型 | 当前 Mock 值 | 说明 |
| --- | --- | --- | --- |
| `archived` | bool | `true` | 是否已归档为星 |
| `reason` | string \| null | `null` | 未归档 / 异常原因 |
| `degraded` | bool | `false` | 是否降级凝星 |

- 重复关闭返回 `status="already_closed"`，并带 `archived=false`、`reason=null`、`degraded=false`；
- 当前为本地 Mock 凝星，**未接 WF2**，不调用 B。

### A3. Star 增加 classic_note / care_note

- `stars` 表新增两个可空 `Text` 字段：`classic_note`、`care_note`；
- `StarOut` 暴露这两个字段，历史数据与当前 Mock 凝星均为 `null`；
- 字段语义待 WF2 确认，A 侧只存储与展示，不在本轮生成。

### A4. UserProfile 独立表

- 新表 `user_profiles`：`user_id` 主键，`portrait` / `config_suggestions` / `evidence` 均为 JSON，`updated_at`；
- `GET /api/v1/users/me/profile`：无记录直接返回
  ```json
  { "portrait": null, "config_suggestions": [], "evidence": [] }
  ```
  不建默认行、不触发 WF3；
- 画像结果**不自动写入** `user_configs`，避免与 WF3 的覆盖策略冲突。

---

## 2. B 待补（4 项）

| # | 待补项 | 影响 |
| --- | --- | --- |
| B1 | WF1 流式事件字段与顺序最终确认（`meta` / `text_delta` / `control_cmd` / `response_meta` / `error`），尤其 `control_cmd` 是否仅限 `command.display / command.voice / command.light` | 决定 A 是否切换真实流式网关 |
| B2 | WF2 凝星字段与枚举：`four_symbol` / `color` / `emotion_type` / `tags` 的取值，以及 `classic_note` / `care_note` 的生成规则 | 决定 close 真实落星与 StarOut 语义 |
| B3 | WF3 画像输出结构：与 `user_profiles.portrait / config_suggestions / evidence` 对齐的 schema 与覆盖策略（增量 or 全量） | 决定画像写入与 `GET /users/me/profile` 的数据来源 |
| B4 | WF1 错误码枚举与降级语义：`error_code` / `degraded` / `safety_intercepted` / `side_effects` 的取值与触发条件 | 决定 `error` 事件与兜底策略 |

---

## 3. 本轮边界

- 未修改 `backend/app/workflows/**`、`ai-workflows/**`、`app-android/**`、`**design/**`；
- 未把 orchestrator 切到 `ConversationWorkflow.stream`（该方法目前不存在）；
- 未实现 WF2 落星、未实现 WF3 触发与写库；
- 未改现有 SSE 事件名与已有字段，仅新增 `response_meta` 默认字段。
