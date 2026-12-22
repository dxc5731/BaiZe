# BaiZe 第二轮双链路后端与 ESP32 联调报告

本轮已完成后端即时体征链路、WF1 图片与对话链路、数据库剧本、ESP32 双通道模拟和浏览器联调台。联合回归 **100 项通过，0 项失败**。浏览器实际完成一分钟呼吸练习，数据库记录心率从 114 降至 82 bpm，按约定改善量为 **+32 bpm**。四幕使用 seed 42 的演示数据。

## 1. 本地复现

在 BaiZe 仓库根目录运行以下命令。首次启动会准备 Python 环境、安装依赖并执行迁移。

```powershell
python app-android/dev.py
```

打开 [穿戴联调台](http://127.0.0.1:8000/demo/watch-stage)。端口占用时可运行 `python app-android/dev.py --port 18472`，相应修改浏览器和模拟器的端口。本轮使用该备用端口实测启动，页面、JS、CSS 和两张 PNG 均返回 HTTP 200。测试服务已关闭。

1. 首页显示组会弹窗预览。点击“一键灌库”会为当前账户重置演示域，写入林澈 14 天记录。第一次操作自动注册独立演示账户，令牌保存在当前标签页的 sessionStorage。也可以用“连接账户”填入已绑定设备的登录令牌。若换库后旧令牌失效，首次请求返回 401 并清除缓存，再次操作会创建演示账户。
2. 点“操场慢跑”查看静默原因。点“组会前夕”查看共情弹窗。鼠标滚轮或拖动可在两屏之间切换，第二屏有基线、记忆出处和数据来源。点“呼吸1分钟”按 4、2、4 秒循环 6 次。完成后自动写回，失败时可重新保存。已处理的同一幕可以通过重新灌库再次体验。
3. 点两张图分别推进至周三与周五，页面会上传真实 PNG、建立新会话并读取 SSE。点“查看证据链”可审阅路由、场景、证据 ID、召回事实或快照。可通过“上传其他图片”使用自己的图片。开启“清醒熬夜提醒”后重播周五，观察无振动提示。
4. 联调物理设备或命令行模拟器时，页面使用与设备绑定相同的用户。由一个终端完成呼吸即可。WS 设备应在播放组会幕前上线，HTTP 轮询端可在事件送达后 5 分钟内拉取。

启动脚本使用 `app-android/.venv/baize-dev.db`。从 `backend/` 直接运行 Alembic 的本地默认库为 `backend/baize.db`。两者独立，本轮在升级前分别备份，均已升级至 `9cb250f816da`。测试灌库、浏览器录入和模拟器回传使用隔离测试库。

## 2. 四幕实测

剧本时间为东八区 2026-12-05 至 12-18。L0 共 **20,160 个分钟桶**，L1 共 **138 段**，每天 8 至 12 段。压缩率取 `1 - 138 / 20160`，结果 **99.32%**，口径为记录数。灌库写入 14 条日汇总、24 组个人基线、4 条称重、3 条长期记忆和 2 条准备记录。连续两次 seed 验证行数一致。

| 剧本时刻 | 当下体征 | 门控与 Kernel A 实测 | 路由与设备结果 |
| --- | --- | --- | --- |
| 周六 12-12 19:15 | HR 128，慢跑 | exercise，运动期跳过静息负荷 | `suppress_habit_or_flow`，原因 `exercise`，poll 为空 |
| 周一 12-14 08:50 | HR 114，RMSSD 19 ms | acute_stress，5 分钟越界率 80%，d2 0.8717，high_load | `empathy_empower_popup`，设备弹窗、灯光与 App 广播，练习完成 |
| 周三 12-16 15:30 | HR 65，体重 78.0 kg | normal，d2 0.1613，low_load | `observe_quietly`，手机消费体重趋势和控糖目标 |
| 周五 12-18 01:45 | HR 108，个人深夜基线 65.57 | sustained_stress，15 分钟越界率 100%，d2 0.7867，high_load | `suppress_habit_or_flow`，原因 `sleep_dnd`，保存分档、睡眠债和高负荷快照 |

浏览器回放四幕后，隔离库中四条事件依次为 `suppressed / completed / suppressed / suppressed`。账本包含 14 条 sleep、4 条 body_trend、3 条 heart_rate、4 条 watch_assessment、2 条 event_scene，共 27 条，派生链接 20 条。

### 周一的完整 ESP32 弹窗

晨间静息基线 HR 65.7 bpm、RMSSD 45.7 ms。09:00 组会进入提前 20 分钟的匹配窗，召回“精读完4篇论文”和“和师兄对过PPT思路”。首屏只使用能放进 40 字的实际证据，同时返回两条真实星辰 ID。下列 popup_id 来自本次浏览器测试账户，其他账户以接口返回为准。

```json
{
  "popup_id": "9955d602-1932-55e6-b885-2e3bd95cf3f4",
  "fullscreen": true,
  "priority": "normal",
  "vibrate_mode": "gentle_double",
  "star_color_hex": "#D9822B",
  "top_status_line": "HR 114 | HRV 19ms",
  "title": "组会前稳一下",
  "primary_text": "快到9点组会啦，这几天你精读了4篇论文，还和师兄对过PPT。慢慢来。",
  "scroll_detail_text": "[演示数据]晨间静息基线66，当前心率114。长期记忆提到周一9点组会。",
  "buttons": [
    {"button_id":"start_breathing","label":"呼吸1分钟","role":"primary","action":"start_breathing"},
    {"button_id":"snooze","label":"稍后","role":"secondary","action":"snooze"}
  ],
  "breathing_guide": {
    "duration_sec":60,"inhale_sec":4,"hold_sec":2,"exhale_sec":4,"cycles":6,
    "phase_texts":["吸气 4秒","屏息 2秒","慢呼 4秒"]
  }
}
```

浏览器实测 accepted 至 completed 相隔约 60.12 秒。数据库写入 `duration_sec=60`、`pre_hr_bpm=114`、`post_hr_bpm=82`、`hr_delta_bpm=32.0`。心率变化按后减前为 -32 bpm，改善量按前减后为 +32 bpm，上升时保留负值。模拟器选择 helpful，返回 `weight_delta=0.15`。页面只声明练习完成，发送 done。测试通过同一 event_id 重发结果，确认只有一条动作反馈。报告中 `medical_data.biometrics.breathing_sessions_count=1`，`avg_hr_drop_after_breathing_bpm=32.0`。

### 周三奶茶蛋糕图

四次称重均为剧本内早 08:00 的记录，日期依次为 12-05、12-09、12-13、12-16。76.2、76.8、77.4、78.0 kg，首尾差 +1.8 kg，周斜率约 +1.11 kg，趋势 rising。图像事件为 `high_sugar_diet`。两次图片消息文字均为“陪我看看这个吧”。以下为离线 SSE 正文实测拼接结果。

> 想吃点甜的放松一下，很能理解。记得你提过，体检血糖血脂临界偏高，正在控糖。体脂秤近14天记录4次，从76.2到78.0 kg，累计+1.8 kg，趋势上升。体重会波动，别把它归到这一餐。要不要选小杯少糖，蛋糕和朋友分着尝？

### 周五凌晨排位图

图像事件为 `late_night_gaming`。该时刻最近三个已结束睡眠日平均 288 分钟，睡眠债 416.745 分钟，弹窗默认静默。整段剧本最后一次起床在当天 07:00，彼时债务为 516.23 分钟。01:45 的对话只使用当时已结束的睡眠记录。

> 这一局还舍不得下线吧。当前心率 108 bpm，高于同时段静息基线 66 bpm，偏高[+2档]，近3日平均睡眠 4.8 小时，滚动睡眠债 417 分钟。这局结束先别开下一把，喝口水，把灯调暗，给自己几分钟慢慢静下来，好吗？

显式开启 `allow_awake_latenight_popup` 的复测得到“深夜早点休息”，振动模式 none。开关默认 false。例外触发要求处于深夜、静息、当前仍越界、满足压力门控、睡眠债至少 300 分钟。睡眠、运动、恢复期继续静默。危急极值先走安全提示。

## 3. HTTP 协议清单

所有业务路径以 `/api/v1` 开头。普通 JSON 成功信封为 `{"code":0,"data":{},"msg":""}`。登录态为 `Authorization: Bearer <JWT>`。表中“设备”支持 `X-Device-Id` 配合 `X-Device-Key`，也可将 ID 放在 `?device_id=...`，密钥仍需提供。后端解析默认绑定用户，单人绑定时使用唯一用户。裸设备号返回 401，多人绑定且没有有效默认用户返回 403。用户归属由鉴权确定。

| 方法与相对路径 | 身份 | 请求与响应要点 |
| --- | --- | --- |
| POST `/wearables/snapshot` | 登录或设备 | 单次心率、血氧、睡眠及带时间和身高的实测体重。兼容 Android 的 current_hr、sleep_hours、deep_sleep_hours、updated_at、data_source 等。返回相应汇总或窗口评估 |
| POST `/wearables/stream-window` | 登录或设备 | samples 为 1 至 7200 行，跨度最多 2 小时。expected_per_minute 默认 1。返回 event_id、decision、latest、gate、segments、baselines、sleep、body_trend、evidence、snapshot、popup_payload 和 status。重复已处理窗口返回 duplicate |
| POST `/wearables/body-measurements` | 登录或设备 | measured_at、weight_kg、height_cm，选填 body_fat_pct。返回 BMI、近 14 日次数、首尾差、周斜率、trend。同一时刻相同记录幂等，内容冲突返回 409 |
| GET `/wearables/overview` | 登录 | 可选 is_demo。返回 as_of、最新体征、当日 L1、时段基线、睡眠、14 日称重及趋势、最新快照 |
| DELETE `/wearables/demo-data` | 登录 | 清理当前账户演示域的健康记录、派生链接、快照、事件、反馈、记忆、星辰、演示消息与演示报告，清除内存窗口 |
| POST `/wearables/consent-revoke` | 登录 | 传 consent_scope 和 is_demo。递归撤销证据与派生链接，关联快照到期，按授权域软删除体征与事件。返回 revoked 数量。演示 local_only 同步隐藏关联演示内容 |
| GET `/interventions/esp32/poll` | 登录或设备 | 最近 5 分钟内待处理弹窗。空时 data 为 null。相同 event_id 由终端去重。返回 event_id、is_demo、popup_payload |
| POST `/interventions/{event_id}/action` | 登录或设备 | 点击动作或练习结果。返回 status、hr_delta_bpm、weight_delta、duration_sec、feedback_result。错误按钮或时长返回 422，终态冲突返回 409 |
| POST `/interventions/demo/linche/{stage}` | 登录 | stage 依次为 seed、stage_1_jogging、stage_2_meeting、stage_3_milktea、stage_4_gaming。请求体可省略。选填 reset 和 allow_awake_latenight_popup。响应含压缩统计与该幕评估，seed 返回总览 |

### 样例请求体

业务时间使用带时区 ISO 8601。上报默认 `is_demo=false`、`consent_scope=local_only`，可选 full、local_only、deletable。Android 的 sandbox_demo 自动归演示域。混合账户默认读取实测，只有演示体征的账户自动选择演示域。演示台发消息显式指定 `is_demo=true`。脚本自动灌库，重复 seed 默认复用；一键灌库发送 `{"reset":true}`。

单次快照可包含以下字段。Android 的“今日 08:30”按东八区解析，累计步数与五分钟增量分别处理。称重缺身高时返回 scale_note，计算 BMI 请使用真实身高和实测时间。

```json
{"device_id":"watch","measured_at":"2026-12-14T08:44:00+08:00","current_hr":67,"sleep_hours":6.5,"deep_sleep_hours":1.5,"signal_quality":0.96,"is_demo":true}
```

窗口每行支持合并读数或单指标 metric_type 与 value，时间可用 measured_at、ts 或 timestamp。steps 表示增量，steps_5m 表示五分钟步数。以下为独立测试账户的演示输入。

```json
{
  "device_id":"watch","is_demo":true,"expected_per_minute":1,
  "samples":[
    {"ts":"2026-12-14T08:45:00+08:00","hr":66,"rmssd":46},
    {"ts":"2026-12-14T08:46:00+08:00","hr":114,"rmssd":19},
    {"ts":"2026-12-14T08:47:00+08:00","hr":114,"rmssd":19},
    {"ts":"2026-12-14T08:48:00+08:00","hr":114,"rmssd":19},
    {"ts":"2026-12-14T08:49:00+08:00","hr":114,"rmssd":19}
  ]
}
```

体脂秤上报示例

```json
{"measured_at":"2026-12-16T08:00:00+08:00","weight_kg":78.0,"height_cm":178,"body_fat_pct":22.9,"is_demo":true}
```

按钮使用当前载荷中的 action。支持 start_breathing、snooze、recent_activity、feeling_tense、remeasure、acknowledge。练习开始发送 `{"action":"start_breathing"}`，完成后发送以下请求。反馈可选 helpful、no_effect、unwell，兼容 better、done、skipped。状态变更和动作反馈在一个事务中提交。

```json
{"action":"breathing_completed","pre_hr_bpm":114,"post_hr_bpm":82,"duration_sec":60,"feedback_result":"helpful"}
```

### 手机长链路与报告

- POST `/uploads`，multipart 表单含 `kind=image` 和 file。POST `/sessions/` 建立会话。POST `/sessions/{id}/messages` 携带 content、attachments、可选 device_context、multimodal、client_time、is_demo。attachments 可直接放上传结果对象。请求示例中的文件名替换为上传返回值。
- SSE 的 text_delta 组合为正文。response_meta 新增 event_scene、health_basis，其中有 facts、memory_ids、evidence_ids、segment_id、baseline_id 与 is_demo。state_snapshot 保留即时快照，相关事件同时返回 window_7d。message_end 表示本次流结束。
- POST `/reports` 传 `{"style":"medical_reference","period_start":"2026-12-05","period_end":"2026-12-18","is_demo":true}`。返回 medical_data.biometrics 或 guofeng_data.biometrics。含休息分档心率范围、睡眠均值、最新睡眠债、14 日体重变化、完成练习次数与有符号平均回落。

```json
{"content":"陪我看看这个吧","attachments":[{"kind":"image","url":"/static/image/<filename>.png"}],"is_demo":true}
```

## 4. WS 与命令行模拟器

- 设备连接 `/api/v1/device/ws?device_id=<硬件编号>`，携带 X-Device-Key。沿用 device.hello、sensor.event/poke、command_ack、command.display 和 command.light。新上行 `sensor.vitals_window` 的 payload 与 stream-window 相同，`watch.popup_action` 的 payload 额外含 event_id。服务端返回 watch.ack 或 watch.error，可回显上行 message_id。
- 评估提交后，向在线且绑定归属正确的设备发送 command.watch_popup，随后发送 command.light，取同一 star_color_hex。事件初始送达状态为 delivered，表示已可分发。硬件回执按 command_id 单独处理。状态迁移留痕，练习路径为 delivered → accepted → completed，稍后进入 dismissed，静默决策为 suppressed。
- `/api/v1/app/ws` 使用登录令牌，沿用 Authorization 与已有 query 方式。浏览器使用 `baize.app.v1` 和 JWT 作为两个握手子协议参数，服务端选中前者，避免将令牌写入 URL。App 收到 `watch.popup`，payload 与手表共用同一事件。

以下为信封结构，popup_payload 处填入第二节完整对象。

```json
{"type":"command.watch_popup","command_id":"<command_id>","expires_at":"2026-12-19T08:34:00Z","priority":"normal","payload":{"event_id":"<event_id>","is_demo":true,"popup_payload":{}}}
```

```json
{"type":"command_ack","command_id":"<command_id>"}
```

```json
{"type":"watch.popup_action","message_id":"watch-02","payload":{"event_id":"<event_id>","action":"breathing_completed","pre_hr_bpm":114,"post_hr_bpm":82,"duration_sec":60,"feedback_result":"helpful"}}
```

模拟器从环境变量 BAIZE_DEVICE_ID、BAIZE_DEVICE_KEY 读取已绑定设备身份，或传 --device-id 和 --device-key。HTTP 模式也可从 BAIZE_TOKEN 或 --token 读取登录令牌。使用后端环境执行下列任一命令，--once 表示处理一次后退出。--base-url 默认 http://127.0.0.1:8000。

```powershell
app-android/.venv/Scripts/python.exe scripts/health_simulator/mock_esp32_watch.py --mode ws --once
app-android/.venv/Scripts/python.exe scripts/health_simulator/mock_esp32_watch.py --mode http --once
```

两个模式分别通过真实 Uvicorn 连接走完 60 秒并成功退出，均得到 `status=completed, duration_sec=60, hr_delta_bpm=32.0, feedback_result=helpful`。模拟器只对带呼吸引导的演示事件自动上报模拟心率，实测事件仅展示。

## 5. 实现与数据边界

| 代码位置 | 本轮职责 |
| --- | --- |
| [协作契约](../design/接口与数据/接口契约-冻结版.md) | 补充双通道消息、健康场景和数据域约定 |
| [体征内核](../ai-workflows/algorithm-collab/health_kernel/) | 体重趋势要求首尾差 ≥0.8 kg 且斜率 >0.2 kg/周，下降使用对称阈值。测量不足三次时保留空趋势。睡眠与体重证据按汇总内容区分修订 |
| [干预内核](../ai-workflows/algorithm-collab/intervention_kernel/) | 周期记忆和实际准备记录决定文案，严格执行标题 8、正文 40、详情 60、按钮 6 字和纯文字白名单。加入清醒熬夜例外和设备证据隔离 |
| [接入服务](../backend/app/services/health/ingestion.py) | 内存环按用户、演示域、设备、授权范围区分。按分钟去重和质量校验，处理运动与 20 分钟 EPOC。对重叠窗口重算本设备尾段，恢复冷却，防止旧低值误解锁。批次中曾连续命中危急阈值时优先安全事件 |
| [存储](../backend/app/services/health/store.py) 与 [剧本服务](../backend/app/services/health/demo.py) | 从第一轮剧本构建 L1 和 L2，在实际数据库中按剧本时刻读取历史、记忆与星辰，重跑当幕门控和 Kernel A。更新体征、基线、账本、派生链接、快照和干预事件。设备快照有效期 2 小时，演示快照 24 小时。WF1 读取实时心率时另限近 15 分钟 |
| [设备事件](../backend/app/services/health/events.py) 与 [API](../backend/app/api/v1/wearables.py) | 归属校验、提交后广播、HTTP 轮询、动作状态迁移、同结果重复完成幂等、撤销与清理 |
| [场景抽取](../backend/app/workflows/visual_context_workflow.py) 与 [健康上下文](../backend/app/services/health/context.py) | 核验上传归属和磁盘路径，限制图片像素，缩至最长边 1024，纠正方向并转为 JPEG Data URI。视觉模型总等待上限 2.5 秒。使用样图字节指纹、文本和元数据降级。先生成场景证据及父链接，再融合即时与七日证据 |
| [WF1 消息](../backend/app/api/v1/messages.py) 与 [对话工作流](../backend/app/workflows/conversation_workflow.py) | 处理 fixed_5 的 archived、resolved、superseded，归入 archived 并保留变化依据。按用户和演示域查询最近 50 条动作反馈，传入 match_action_card。appetite_change 经 legacy_bridge 进入 d5 的 diet_context。访客隔离、红旗优先、主客观冲突轻核实 |
| [WF6](../backend/app/api/v1/reports.py) | 从分档、日汇总、体重和完成事件计算统计。实测 local_only 体征走本地报告分支。手机对话关联本地限定体征时使用离线个性化回复 |
| [联调台](../backend/app/watch_stage/) 与 [模拟器](../scripts/health_simulator/mock_esp32_watch.py) | 原生 HTML、CSS、JS，240×280 纯文字表屏、星色边框、实时倒计时、双屏手势、SSE 证据预览。两张原创样图由 Pillow 绘制，位于 [demo_assets](../backend/app/watch_stage/samples/demo_assets/) |

### 场景相关性与降级

饮食场景只取相关体重事实和控糖目标。深夜场景取心率、个人基线偏差、近期睡眠均值与睡眠债。周期压力场景取近七日已完成的准备证据。运动场景提示当前活动状态。离线无 Key 与首字前模型超时均可使用已召回事实。视觉模型可用时接收压缩图片；两张样图改名为 photo.png 后，离线仍能按内容识别。对其他照片，离线识别能力限于文字及标签等明确线索，缺乏线索时保持 general_chat。已输出正文后发生流中断时沿用现有 SSE 错误语义。

### 数据库与运行条件

- 本轮 [增量迁移](../backend/alembic/versions/9cb250f816da_dual_link.py) 接在第一轮 8 表之后。memories、stars、action_feedbacks、messages、reports 增加 is_demo，旧记录默认 false。physio_segments 增加 device_id，physio_daily_summaries 增加 wake_at 和 bedtime，intervention_events 增加 duration_sec。健康表 JSON 字段沿用跨库类型。
- 清理按当前用户和演示标记过滤。演示会话的消息、演示报告与实测域隔离。原上传服务保存的用户图片和账户仍由原有接口管理。撤回沿 evidence_links 递归标记 revoked，派生快照到期，后续健康查询过滤失效行。重建已撤回的林澈剧本需显式 reset。
- L0、WS 在线连接与剧本构造缓存使用单进程内存。采用仓库单 Worker 部署，重启后由设备重新提供连续窗口。每路环最多保留 14,400 条指标，最多缓存 128 路。已处理分钟的旧窗口按幂等重试返回，设备按完整分钟提交。各阶段可跳转，整段剧本预置在库中，按事件时点装配对话和当幕输入。API 的分档列表描述已写入的节律段，当前时刻读数以 latest 为准。
- 演示台和模拟器实测均在本机完成。OPPO 真机 SDK 为第一轮占位适配器。本轮使用软件模拟 ESP32，通过无 Key 和模拟网络超时验证降级，外部在线模型输出及实体屏幕字库、灯效、振动还需真机验证。

## 6. 迁移、测试和复核

在 backend 目录使用安装了 requirements.txt、pytest、pytest-asyncio 的验证环境执行。联合运行采用 importlib，避免不同目录下同名测试文件冲突。

```powershell
python -m alembic upgrade head
python -m alembic check
python -X utf8 -m pytest --import-mode=importlib -q -o asyncio_default_fixture_loop_scope=function tests ../ai-workflows/algorithm-collab/tests ../ai-workflows/algorithm-collab/kernel_a/tests/test_kernel_a.py ../ai-workflows/tests --tb=short
```

| 验证项 | 结果 |
| --- | --- |
| backend/baize.db | 7f7470753a0b → 9cb250f816da，alembic check 输出 No new upgrade operations detected，integrity_check 为 ok，foreign_key_check 为空 |
| app-android/.venv/baize-dev.db | 经原启动脚本从 a7c4e1f9b2d6 升至 9cb250f816da，integrity_check 为 ok。OpenAPI 确认 9 条新增业务路径 |
| SQLite 副本与空库 | 验证增量迁移、回退及再升级，隔离空库完整升级到 head |
| PostgreSQL 16 | 临时实例实际升级、回退到 a7c4e1f9b2d6、再次升级成功，并实际执行账本、撤回及事件状态测试 |
| 第一轮全套 | 61 项通过，包含算法协作新增测试、原 Kernel A 和 ai-workflows/tests。冻结签名测试保持原样 |
| backend/tests 原有用例 | 32 项通过，包含工作区已有 film 相关测试 |
| [第二轮测试](../backend/tests/test_dual_link_e2e.py) | 7 项通过。TestClient 使用独立数据库、隔离上传目录和受控模型客户端 |
| 联合执行 | **100 passed in 16.99s**，以上三组只计一次 |
| 浏览器 | Chrome / Playwright 实测 1440×900 和 390×844，手表区域 240×280，滚动至第二屏、拖回首屏、真实 60 秒倒计时、两次上传及 SSE 回复通过 |
| 代码检查 | 新增服务、接口、模拟器、增量迁移和本轮算法改动的 Ruff 检查通过。git diff --check 通过，Git 对已有 film 等文件提示换行符转换 |

本轮新增测试覆盖以下场景。

1. 四幕灌库、重复灌库、设备和 App WS、HTTP 轮询、动作回执、报告统计、两图消息、深夜开关、撤销与清理。
2. 设备凭证、体重实测、睡眠快照、WS 危急值和 HTTP 重试。
3. 多设备同时间窗口隔离、冷却与滞回、批次中间危急值。
4. 过期记忆归档、反馈实际传入匹配函数、访客和演示域隔离。
5. 使用 httpx.MockTransport 模拟视觉和对话超时，核对 JPEG Data URI、相关性提示词、数字兜底及跨用户图片拒绝。
6. 首尾差较大但周斜率过弱时保持 stable，校验饮食维度映射。
7. Android sandbox_demo、迟到睡眠汇总重算、重复上报和不同域撤销。

从仓库根目录再次执行 `python -X utf8 scripts/health_simulator/replay_linche.py`，输出与第二节四幕的压缩率、路由、体重、睡眠和心率变化一致。现有未提交的 film.py、test_film.py、流光成册文档及其他工作区文件已保留。开发分支为 `feat/android-client-v1`，本轮交付保留在工作区。
