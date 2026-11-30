# API 契约

> **版本：v1.0（核心接口冻结，2026-11-29）**
> 请求/响应字段、错误码和分页等细节可增量补充；新增/修改需更新本文件并告知三人。
> App 使用 JWT；硬件网关使用独立服务密钥。普通业务 REST，对话回复 SSE，双端实时事件 WebSocket。

## 一、通用约定

- Base URL：`/api/v1`
- 时间：ISO 8601，东八区。
- JSON 编码：UTF-8。
- App 鉴权：`Authorization: Bearer <JWT>`。
- 设备鉴权：`X-Device-Key: <service-key>`（仅服务端/网关可用，客户端不得持有）。
- 资源 ID：UUID v4。
- 成功响应暂统一为：`{ "code": 0, "data": ..., "msg": "" }`。
- 错误响应暂统一为：`{ "code": <非0>, "data": null, "msg": "..." }`。

## 二、冻结接口清单

### 账号

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| POST | `/auth/register` | 注册 | 无 |
| POST | `/auth/login` | 登录并获取 JWT | 无 |

### 会话与消息

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| GET | `/sessions/current` | 获取当前用户的暂存会话；无则返回空 | JWT |
| POST | `/sessions` | 创建新会话 | JWT |
| GET | `/sessions/{session_id}/messages` | 获取会话历史 | JWT |
| POST | `/sessions/{session_id}/messages` | 发送消息并以 SSE 返回回复 | JWT |
| POST | `/sessions/{session_id}/close` | 用户确认凝星并闭合会话 | JWT |

### 星与星图

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| GET | `/stars` | 获取星列表；支持四象、颜色、日期筛选 | JWT |
| GET | `/stars/{star_id}` | 获取星详情 | JWT |
| PATCH | `/stars/{star_id}` | 修改标题、颜色、标签等用户可编辑字段 | JWT |
| DELETE | `/stars/{star_id}` | 删除星 | JWT |
| POST | `/stars/{star_id}/reviews` | 新增重评快照 | JWT |
| POST | `/stars/{star_id}/continue` | 从星发起续谈 | JWT |

### 长期记忆

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| GET | `/memories` | 获取当前用户长期记忆 | JWT |
| PATCH | `/memories/{memory_id}` | 编辑记忆 | JWT |
| DELETE | `/memories/{memory_id}` | 删除记忆 | JWT |

### 动作卡与反馈

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| GET | `/actions` | 按状态/类别获取动作卡 | JWT |
| POST | `/actions/{action_id}/feedback` | 提交动作反馈 | JWT |

### 用户配置与设备

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| GET | `/config` | 获取用户配置 | JWT |
| PUT | `/config` | 更新用户配置 | JWT |
| POST | `/devices/bind` | 绑定设备 | JWT |
| DELETE | `/devices/{device_id}/bind` | 解除绑定 | JWT |

### 硬件网关预留接口

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| POST | `/gateway/devices/heartbeat` | 设备上线/心跳 | Device Key |
| POST | `/gateway/sessions/{session_id}/messages` | 硬件端消息输入（后续支持 SSE） | Device Key |
| POST | `/gateway/sessions/{session_id}/close` | 硬件端会话结束 | Device Key |
| POST | `/gateway/events` | 传感器/互动/执行回执事件上报 | Device Key |
| GET | `/gateway/devices/{device_id}/config` | 拉取设备配置 | Device Key |

> 网关接口本阶段用于桌搭真实接入；耳机、手表接口仅保留语义扩展，不纳入本阶段联调。

## 三、SSE 对话事件格式（初稿）

请求：`POST /sessions/{session_id}/messages`，`Content-Type: application/json`，`Accept: text/event-stream`。

```text
event: message_start
data: {"message_id":"<uuid>"}

event: text_delta
data: {"text":"这几天听起来"}

event: text_delta
data: {"text":"确实有些累。"}

event: response_meta
data: {"expression":"empathetic","action_card_id":null}

event: message_end
data: {"assistant_message_id":"<uuid>"}

```

错误：

```text
event: error
data: {"code":"llm_failed","message":"暂时无法生成回复"}
```

事件名称和字段为初稿，后端与客户端联调前冻结。

## 四、桌搭与后端通信契约（v1.0 决策）

### 4.1 通信方式

- **桌搭主动向云端建立 WSS 长连接**（WebSocket over TLS），服务端不直接访问桌搭内网地址。桌搭通常位于 NAT/校园网/家庭路由器之后，采用设备主动连接可避免端口映射。
- App 普通业务使用 HTTPS REST；对话回复使用 HTTPS SSE。桌搭控制与事件使用 WSS。
- 桌搭语音原始音频不通过本契约传输。由桌搭侧/第 2 层完成采集与 ASR 后，上报转写文本；若未来确需传音频，另行设计上传协议和授权规则。
- 传感器具体清单、采样频率和场景识别算法暂不在本契约冻结；统一通过 `sensor_snapshot` / `scene_event` 事件承载，并需标明来源、时间和有效性。

### 4.2 设备认证与会话建立

1. App 用户通过一次性配对码完成账号与桌搭绑定；配对码只用于绑定，不作为长期连接凭证。
2. 桌搭使用唯一 `device_id` 和设备专属凭证连接 WSS；凭证由设备预置或配对后安全下发，按设备撤销/轮换。禁止把用户 JWT 写入桌搭固件。
3. 连接建立后，桌搭首先发送 `device.hello`，服务端校验设备状态并返回 `connection.accepted` 与必要的设备配置版本。
4. 服务端通过当前 WSS 连接向桌搭下发控制指令；桌搭离线时不尝试从公网主动连接设备。可持久化的配置由设备重连后拉取，时效性指令过期后不补发。

### 4.3 统一消息信封

客户端与服务端消息统一使用 JSON 信封：

```json
{
  "version": 1,
  "message_id": "uuid",
  "type": "device.hello",
  "device_id": "device-identifier",
  "occurred_at": "2026-11-30T12:00:00+08:00",
  "payload": {}
}
```

`message_id` 用于幂等与排查；`occurred_at` 为事件发生时间；服务端另记录接收时间。传感器值还需包含单位、来源、有效/缺失状态；具体字段留待硬件清单确定。

### 4.4 桌搭上行事件

| 类型 | 方向 | 用途 | 一期 |
|---|---|---|---|
| `device.hello` | 桌搭 → 服务端 | 建立连接、声明固件版本/能力 | 必做 |
| `device.heartbeat` | 桌搭 → 服务端 | 心跳与在线状态维护 | 必做 |
| `device.sensor_snapshot` | 桌搭 → 服务端 | 上报一组传感器摘要；不预设具体传感器字段 | 按实际硬件启用 |
| `device.scene_event` | 桌搭 → 服务端 | 上报场景识别结果及置信度/时间 | 按实际硬件启用 |
| `device.interaction` | 桌搭 → 服务端 | 触摸、按键等交互事件 | 必做（使用到时） |
| `device.transcript` | 桌搭 → 服务端 | 上报 ASR 转写文本并进入对话链路 | 必做（若桌搭语音对话纳入一期） |
| `device.command_ack` | 桌搭 → 服务端 | 回报控制命令执行结果 | 必做 |

### 4.5 服务端下行指令

| 类型 | 方向 | 用途 | 确认/过期策略 |
|---|---|---|---|
| `device.config_sync` | 服务端 → 桌搭 | 唤醒词、音量、皮肤、隐私开关等配置版本同步 | ACK；重连后可拉取最新版本 |
| `device.display_state` | 服务端 → 桌搭 | 灯色/表情/待机状态更新 | ACK；新状态可覆盖旧状态 |
| `device.speak` | 服务端 → 桌搭 | 播放短提示或回复文本（由设备侧 TTS 或第 2 层处理） | ACK；设短 TTL，过期不补播 |
| `device.reminder` | 服务端 → 桌搭 | 下发提醒任务 | ACK；按提醒任务 ID 幂等，遵守免打扰策略 |
| `device.interaction` | 服务端 → 桌搭 | App 触发的戳一戳/顺毛等互动 | ACK；过期不补发 |
| `device.star_created` | 服务端 → 桌搭 | 凝星完成后通知展示星辰信息 | ACK；可在重连后查询未读状态 |

所有需确认的下行指令包含 `command_id`、`created_at`、`expires_at` 和 `payload`。桌搭对重复 `command_id` 不重复执行，并返回 `device.command_ack`，状态为 `accepted` / `completed` / `failed` / `expired` 之一。

### 4.6 心跳、重连与离线规则

- 桌搭定期发送心跳；心跳间隔、在线超时阈值由部署配置决定，确认硬件功耗与网络条件后再定数值。
- 断线后桌搭采用带随机抖动的指数退避重连；重新连接后重新认证并发送 `device.hello`。
- 重连后先同步最新配置版本，再上报本地缓存且尚未确认的事件（若硬件支持本地缓存）。事件保留原始发生时间并保证 `message_id` 幂等。
- 非持久、时效性指令（如灯色动效、短语音、轻互动）过期即丢弃；持久配置以服务端最新版本为准；提醒仍由服务端任务状态和有效期控制。
- 设备离线时 App 与云端业务继续可用；界面显示桌搭离线，不把未送达命令显示为已执行。

### 4.7 WebSocket 双端事件（App）

App WebSocket 仅在确有实时同步需要时连接，使用用户 JWT；设备使用独立设备凭证，二者身份空间隔离。App 侧事件包括：`device_status`、`config_updated`、`interaction`、`reminder_receipt`、`star_created`。App 不直接与桌搭建立局域网连接，所有跨端事件由服务端鉴权、路由与记录。

### 4.8 桌搭通信安全要求

- 全程 WSS/TLS；设备凭证按设备隔离、可撤销、可轮换。
- 服务端校验 `device_id` 与绑定关系；设备不能仅凭消息体指定任意 `user_id` 访问用户数据。
- 场景/传感器事件只提供给设备绑定用户及授权范围内的业务流程。
- 不在日志中记录设备密钥、原始语音或非必要敏感数据。
- 设备配置和指令按版本/命令 ID 校验，拒绝过期、重复或未授权指令。


## 五、APP 内部：WebView 与 Compose 壳通信契约

此部分为 App 内部通信，不经过后端，用于星野/识人卷特色页与原生壳交互。

### 通信方式
- 壳 → WebView：`evaluateJavascript` 或 `WebMessage`。
- WebView → 壳：优先 `WebMessage`；兼容需要时使用受限的 `JavaScriptInterface`。
- WebView 页面不持有长期 JWT；网络请求原则上由原生壳统一代理（实现方式待验证）。

### 事件（待定字段）

| 方向 | 事件名 | 说明 |
|---|---|---|
| 壳 → Web | `setStarData` | 下发星图数据 |
| 壳 → Web | `setUserConfig` | 下发用户配置 |
| 壳 → Web | `setDeviceStatus` | 下发设备状态 |
| Web → 壳 | `onUserAction` | 凝星、续谈等用户操作 |
| Web → 壳 | `requestNativeFeature` | 请求打开原生能力 |
| Web → 壳 | `navigateBack` | 请求返回原生页面 |

## 六、v1.0 暂不纳入的接口

- 双风格报告生成与 PDF 导出。
- AI 自主关怀调度与完整提醒管理。
- 穿戴数据上传及画像报告接口。
- 灵签、五音播放器、声线复刻。
- 共护完整绑定及转介服务。

## 七、待补充但不阻塞开工

- 各接口请求/响应字段明细、分页、过滤参数。
- 错误码编号表。
- SSE 断线重连与取消生成语义。
- WebSocket 设备连接模式与事件 ACK 机制。
- 文件上传签名、限制和存储地址策略。
- APP WebView 与 Compose 壳的最终网络代理方式。

## 修订历史

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-11-29 | 初始接口骨架 |
| v1.0 | 2026-11-29 | 冻结一期核心 REST/SSE 接口，增加设备网关预留和 App 内通信契约 |
