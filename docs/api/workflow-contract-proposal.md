# A ↔ B 工作流契约提案（待 B 确认，未冻结）

> 状态：**提案**。以下字段由 A 侧根据现有后端模型与接口反推，供 B 侧评审。
> 约定：**字段只增不改**；B 侧可以拒绝或重命名，确认后再同步到后端实现。
> 已实现部分（Mock）仅用于联通验证，不代表最终语义。

---

## 0. 总览

| 工作流 | 用途 | A 侧消费点 |
| --- | --- | --- |
| WF1 | 对话主链路（流式） | `POST /sessions/{id}/messages`（SSE） |
| WF2 | 会话关闭凝星 | `POST /sessions/{id}/close` → `stars` |
| WF3 | 用户画像更新 | `user_configs` / `memories` |
| WF4 | 关怀动作卡推荐 | `action_cards` / `action_feedbacks` |
| WF5 | 每日灵签生成 | `daily_fortunes`（当前离线兜底） |
| WF6 | 周报 / 阶段报告 | 待定（暂无表） |

通用约定：
- 时间统一 UTC ISO8601（`2026-12-01T08:30:00+00:00`）；
- ID 均为字符串；`user_id` / `session_id` 由 A 侧生成；
- 未知字段应被忽略，不得因新增字段报错。

---

## 1. WF1Input（A → B）

建议字段与来源：

| 字段 | 类型 | 必填 | 来源 |
| --- | --- | --- | --- |
| `request_id` | string | 是 | A 侧每次请求生成，用于链路追踪 |
| `user_id` | string | 是 | JWT |
| `session_id` | string | 是 | `sessions.id`（数据库 UUID） |
| `message` | string | 是 | 本次用户输入 |
| `history` | array | 否 | 最近 N 条消息，`{role, content, created_at}` |
| `memories` | array | 否 | `memories` 中 `status=active` 的条目 |
| `config` | object | 否 | `user_configs` 快照（语气、共情比例、敏感话题、免打扰） |
| `device_context` | object | 否 | 设备在线状态、固件版本、硬件 `device_id` |
| `star_context` | object | 否 | 引星续谈时的 `star_id` 与摘要 |
| `client_time` | string | 否 | 客户端本地时间（带时区） |

```json
{
  "request_id": "req-20261201-0001",
  "user_id": "b1f0c2e4-....",
  "session_id": "5d7a9b31-....",
  "message": "最近总是睡不好，白天也没精神",
  "history": [
    { "role": "user", "content": "今天加班到很晚", "created_at": "2026-12-01T07:50:00+00:00" },
    { "role": "assistant", "content": "辛苦了，先喝口水缓缓。", "created_at": "2026-12-01T07:50:05+00:00" }
  ],
  "memories": [
    { "type": "ongoing_stress", "content": "近期项目上线压力大", "importance": 0.8 }
  ],
  "config": {
    "personality_tone": "gentle",
    "empathy_ratio": 70,
    "sensitive_topics": ["体重"],
    "dnd_start": "23:00",
    "dnd_end": "07:00"
  },
  "device_context": {
    "device_id": "demo-desk-001",
    "online": true,
    "firmware_version": "demo-1.0.0"
  },
  "star_context": null,
  "client_time": "2026-12-01T15:52:00+08:00"
}
```

---

## 2. WF1 流式事件序列（B → A）

建议顺序：`meta` → 若干 `text_delta` / `control_cmd` → `response_meta`；异常时以 `error` 收尾。

### 2.1 `meta`

```json
{
  "event": "meta",
  "request_id": "req-20261201-0001",
  "session_id": "5d7a9b31-....",
  "model": "baize-wf1",
  "started_at": "2026-12-01T07:52:01+00:00"
}
```

### 2.2 `text_delta`

```json
{
  "event": "text_delta",
  "request_id": "req-20261201-0001",
  "delta": "听起来你这几天真的很累，"
}
```

- 前端按到达顺序拼接；`delta` 可为空字符串（保活）。

### 2.3 `control_cmd`

用于让桌搭做展示 / 语音 / 灯光动作，A 侧只允许现有三种指令：

```json
{
  "event": "control_cmd",
  "request_id": "req-20261201-0001",
  "command_type": "command.display",
  "payload": { "state": "listening", "text": "我在听" },
  "ttl_seconds": 30
}
```

约束：
- `command_type` ∈ `command.display | command.voice | command.light`；
- A 侧负责校验设备绑定与在线状态，离线时静默丢弃；
- 不新增 command 类型。

### 2.4 `response_meta`

```json
{
  "event": "response_meta",
  "request_id": "req-20261201-0001",
  "session_id": "5d7a9b31-....",
  "emotion_tag": "tired",
  "risk_level": "low",
  "memory_updates": [],
  "finished_at": "2026-12-01T07:52:08+00:00"
}
```

### 2.5 `error`

```json
{
  "event": "error",
  "request_id": "req-20261201-0001",
  "code": "wf1_timeout",
  "message": "工作流超时",
  "retryable": true
}
```

> 待 B 确认：SSE 事件名是否加 `event:` 前缀、错误码枚举、`control_cmd` 是否需要优先级字段。

---

## 3. WF2Result（会话关闭凝星）

A 侧落库到 `stars`；`code` 需唯一，建议 B 侧生成或由 A 侧生成后回写。

```json
{
  "star": {
    "title": "深夜加班后的疲惫",
    "summary": "连续加班后胸口发闷，想早点休息却停不下来。",
    "four_symbol": "xuanwu",
    "star_host": "玄武",
    "color": "xuanming",
    "emotion_type": "you",
    "scene_tag": "work",
    "tags": ["加班", "疲惫"],
    "source": "workflow",
    "star_time": "2026-12-01T15:52:00+08:00",
    "original_locked": "原始对话摘录……"
  },
  "memory_updates": [
    { "type": "repeated_event", "content": "连续三天加班到 23 点后", "importance": 0.7 }
  ]
}
```

> 待 B 确认：`four_symbol` / `color` / `emotion_type` 的枚举值是否由 B 定义；`original_locked` 的隐私边界。

---

## 4. WF3ProfileResult（画像更新）

对应 `user_configs` 与 `memories`，A 侧只应用白名单字段。

```json
{
  "profile": {
    "personality_tone": "gentle",
    "empathy_ratio": 75,
    "wake_word": "白泽",
    "ignore_foods": ["香菜"],
    "sensitive_topics": ["体重", "婚恋"],
    "care_level": "medium",
    "dnd_start": "23:00",
    "dnd_end": "07:00"
  },
  "memories": [
    { "type": "preference", "content": "喜欢清晨散步", "importance": 0.6, "status": "active" }
  ],
  "evidence": [
    { "source": "session", "ref": "5d7a9b31-...." }
  ]
}
```

> 待 B 确认：`empathy_ratio` 的取值区间（A 当前按整数存储）、画像覆盖策略（增量 or 全量）。

---

## 5. WF4CarePlan（关怀动作卡）

对应 `action_cards`，动作卡种子目录 `ai-workflows/seeds/actions` 待 B 提供。A 侧按 `code` 幂等 upsert。

```json
{
  "items": [
    {
      "code": "AC-BREATHE-478",
      "state_label": "焦虑",
      "timing": "感到紧绷时",
      "duration": "4 分钟",
      "method": "四七八呼吸，循环四组。",
      "contraindication": "如出现头晕请停止",
      "source_ref": "wf4/v1",
      "category": "放松",
      "risk_level": "low"
    }
  ],
  "feedback_prompt": "做完后感觉如何？"
}
```

> 待 B 确认：动作卡 `code` 命名规范、`risk_level` 枚举（A 当前默认 `low`）、是否需要多语言。

---

## 6. WF5Fortune（每日灵签）

A 侧 `GET /fortunes/today` 当前使用离线签库兜底；接入 WF5 后仅替换生成函数，缓存表与接口不变。

```json
{
  "sign_no": "05",
  "sign_title": "云开见月",
  "sign_poem": "云散长空月正明，前路从此不须惊。",
  "yi": "决断、启程、言明心意",
  "ji": "迟疑、拖延",
  "detail": "郁结之事迎来转机，宜快刀斩麻。",
  "source": "wf5"
}
```

> 待 B 确认：是否需要按用户画像个性化、生成失败时的降级策略（A 已有离线签库）。

---

## 7. WF6Report（阶段 / 周报）

暂无对应表，仅为提案。

```json
{
  "period": { "start": "2026-11-24", "end": "2026-12-01" },
  "highlights": ["完成项目上线", "开始规律晨跑"],
  "emotion_trend": [
    { "date": "2026-11-24", "dominant": "you", "score": 0.4 },
    { "date": "2026-11-30", "dominant": "xi", "score": 0.6 }
  ],
  "top_scenes": ["work", "sport"],
  "suggestions": ["本周睡眠偏晚，可尝试提前 30 分钟放下手机"],
  "generated_at": "2026-12-01T08:00:00+00:00"
}
```

> 待 B 确认：报告周期、是否持久化、是否需要按星域聚合的明细。

---

## 8. 待确认清单（给 B）

1. WF1 流式事件的字段名与顺序是否按本文档冻结；
2. `control_cmd` 是否只限制为现有三种 command；
3. WF2 / WF3 的枚举值与覆盖策略；
4. WF4 动作卡种子文件路径、schema 与提交方式（只读目录 `ai-workflows/seeds/actions`）；
5. WF5 生成失败时的降级与缓存刷新规则；
6. WF6 是否需要新建表与接口（A 侧当前无实现）。
