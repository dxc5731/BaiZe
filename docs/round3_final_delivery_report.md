# BaiZe 第三轮收官报告

**联合 Pytest 110 项通过，0 失败。** 生活图文经视觉识别和体征判定进入手表事件，主动聊天进入 WF1。实测三条弹窗正文为 34、35、35 字符。HTTP 和 WebSocket 两种模拟器各完成一次完整的 60 秒练习，数据库记录 114 → 82 bpm，`hr_delta_bpm=+32`。

## 圆屏交给谁，交什么

[给 ESP32 同学的接入任务书与 AI 提示词](esp32_ai_burn_handoff.md) 可单独发送。接手同学从已有显示工程开始，确认实际圆屏参数，先读离线报文，再连接局域网，提交构建记录和圆屏实拍。接手工作限于屏幕内呈现与固件协议对接。圆屏的视觉方案由接手同学完成。现有网页仅作为后端事件触发器、回执和证据检查工具。

实物目前只确认有圆屏。验证时以无需输入也能读到正文与详情为先。仅展示不会生成确认或练习完成记录。若用电脑代为回执，结果只回给调用端，当前 poll 也无法从空包区分“正在慢跑”“没有提醒”“已在别端处理”。手表本机如需展示具体运动状态，要有本机运动输入或明确的演示数据。板型、直径、驱动和偏移由接手同学从实物工程确认。

## 启动与联调

在仓库根目录运行。

```powershell
python app-android/dev.py --host 0.0.0.0
```

电脑打开 [本地联调台](http://127.0.0.1:8000/demo/watch-stage)，点“一键灌库”，再点“ESP32 硬件配网凭证”。在同一手机热点或 Wi-Fi 下使用电脑局域网 IPv4 与端口。若要指定网卡，使用 `--hotspot <电脑IPv4>` 代替 `--host 0.0.0.0`。启动器自动执行 `alembic upgrade head`。本轮沿用版本 `9cb250f816da`，本地开发库查询与迁移日志已核对。

同一账户的演示设备 ID 和密钥可复用。浏览器使用登录令牌读配网信息，设备使用独立的 `X-Device-Id` 与 `X-Device-Key`。服务器按服务端密钥和专属设备身份派生联调密钥，设备表保存摘要。重置演示剧情不删该绑定。演示台默认在当前浏览器会话持有令牌，切换账户需重新获取配网参数。

可用下列命令在电脑上模拟接收端。先在本地环境变量 `BAIZE_DEVICE_ID`、`BAIZE_DEVICE_KEY` 中填入复制结果。两个模式分别运行，每次启动后触发一幕，`--once` 处理一条即退出。模拟器会对演示数据自动执行练习或确认，运行时避免网页抢先处理同一事件。

```powershell
python scripts/health_simulator/mock_esp32_watch.py --mode http --once
python scripts/health_simulator/mock_esp32_watch.py --mode ws --once
```

## 接口与职责

所有 HTTP 业务路径以 `/api/v1` 为前缀。成功 JSON 包含 `code=0`、`data`、`msg`。具体设备请求、空包、三条完整 JSON、五种动作的请求和回包、WS、错误处理、字库清单见交接文档。

| 入口 | 调用方与结果 |
|---|---|
| `POST /uploads` | App 登录用户用 multipart 字段 `kind=image` 与 `file` 上传，后续传返回的 `data` 对象。读取本地图片时检查归属，压缩后转成视觉模型可读的 Data URI。 |
| `POST /wearables/moment-event` | App 发生活图文，写事件证据、派生关联、快照、决策。返回 `scene`、`active_user_moment`、`phone_message_created=false`、`event_id`、`should_popup`、`popup_payload` 等。这个入口没有聊天写入。 |
| `POST /interventions/demo/linche/{stage}` | `seed`、`stage_1_jogging`、`stage_2_meeting`、`stage_3_milktea`、`stage_4_gaming`。`seed` 可重复调用，`reset=true` 重建本账户演示数据。后两幕使用内置图和配文，复用图文识别与路由。 |
| `GET /interventions/esp32/pairing-info` | 登录用户取专属配网信息。配网和 seed 响应标记 `no-store`。 |
| `GET /interventions/esp32/poll` | 设备头或登录令牌获取最新待展示项，按 `event_id` 去重。五分钟窗口内重复轮询同一待处理事件可复现原载荷。 |
| `POST /interventions/{event_id}/action` | `start_breathing` → `accepted`，`breathing_completed` → `completed`；`acknowledge` 与 `snooze` → `dismissed`。重复完成只产生一份动作反馈，冲突数据返回 409。 |
| `WS /device/ws` 与 `WS /app/ws` | 提交后向在线设备下发 `command.watch_popup` 和 `command.light`，App 收到 `watch.popup` 供调试预览。设备动作走 `watch.popup_action`，回 `watch.ack` 或 `watch.error`。App 广播不产生聊天消息。 |
| `POST /sessions/` 和 `POST /sessions/{session_id}/messages` | 主动聊天。`trigger_source=home_voice`、`voice_companion` 或普通 `chat` 支持按情境召回。通过 SSE 的 `text_delta` 和 `response_meta.health_basis` 分别读回复与依据。 |
| `GET /wearables/overview`、`POST /wearables/consent-revoke`、`DELETE /wearables/demo-data` | 核查基线与汇总，按授权撤回或清理演示域。真实与演示数据按用户及 `is_demo` 隔离。 |

### 生活图文请求示例

下例中图片 URL 替换成当前账户的上传结果。`caption` 也接受 `content`，最长 500 字，`attachments` 最多三项。`moment_id` 为可选的客户端重试标识，同一次发布复用，新发布另取一个。相同 ID 改内容返回 409。`client_time` 传带时区时间。`is_demo` 默认为 false，`active_user_moment` 默认为 true，后台被动采样继续走 `wearables/stream-window`。

```json
{
  "moment_id": "linche-game-post-001",
  "caption": "这把逆风翻盘太刺激了，手还在抖，趁手感好再冲一把！",
  "attachments": [{"url": "/static/image/<上传返回的文件名>"}],
  "client_time": "2026-12-18T01:45:00+08:00",
  "is_demo": true,
  "active_user_moment": true
}
```

- 图文识别使用 `visual_context_workflow`。未配置视觉模型或模型超时时，使用预置样图内容摘要、配文与标签。任意新图在离线且缺少描述时，无法保证识别。缺少相关依据时静默记录。识别为饮食但仅讨论控糖、识别为熬夜但只说“睡不着”的文字都不会触发对应的图文弹窗。
- `record_moment` 给图文生成独立 `moment:` 快照，保留 `watch:` 快照供下轮读取。演示回放先记录被动判定，图文判定另记一条。回放切幕会把同账户旧演示域待处理的普通提醒标为 `expired`，避免在下一幕轮询到上一幕。已经接受的练习与危急事件保留。
- 组会和图文弹窗仍经 `Esp32SmallScreenPopupPayload` 校验，体征栏、标题、正文、详情上限为 24、8、40、60，按钮 1～2 个，标签最多 6 字。正文不插入自由配文或星辰原文。

## 四幕实测

林澈演示数据为 `seed=42`。14 天 20,160 个分钟点压缩为 138 条 L1 分档，压缩率 99.32%。有 24 组个人基线、4 次体脂秤实测、3 条长期记忆和 2 条准备记录。体重从 76.2、76.8、77.4 到 78.0 kg。分幕按剧情时点取已发生的测量。

### 周六 19:15 操场慢跑

`stage_1_jogging` 返回 HR 128，`route=suppress_habit_or_flow`，`suppression_reason=exercise`，清空待处理事件后 `poll.data=null`。网页的慢跑状态来自剧本响应。

### 周一 08:50 组会前

- 事件 `stage_2_meeting`，路由 `empathy_empower_popup`。
- 会前先稳一下（34 字符），`HR 114 | HRV 19ms`。
- 快到九点组会了吧？看你静息心跳升得有点急，先跟我慢呼吸一分钟稳稳神。
- [演示数据]静息心率114高于晨间基线66，结合周一9点组会记忆触发。
- 动作 呼吸1分钟 `start_breathing`、稍后 `snooze`。

### 周三 15:30 奶茶蛋糕

- 事件 `stage_3_milktea`，路由 `diet_care_popup`。
- 甜食浅尝提醒（35 字符），`14d +1.8kg | 控糖期`。
- 刚看你晒了奶茶蛋糕，近两周体重涨了1.8kg，控糖期浅尝几口解馋就好。
- [演示数据]识别高糖饮食图文，关联14天体重+1.8kg与体检控糖记忆。
- 动作 记下了 `acknowledge`、稍后 `snooze`。

### 周五 01:45 深夜游戏

- 事件 `stage_4_gaming`，路由 `bedtime_care_popup`。
- 夜深早点睡啦（35 字符），`HR 108 | 均睡4.8h`。
- 这局打得心跳都到108了，你连熬三天平均才睡不到5小时，赢完快去睡吧。
- [演示数据]深夜发游戏图文确认未眠，静息心率108且近3日均睡4.8小时。
- 动作 这就睡 `acknowledge`、稍后 `snooze`。

周一事件关联两条胜任力证据 ID。呼吸完成回包为“心率从114缓到82啦，身体稳住了。还紧张的话来首页跟我语音聊聊。” 周三的关怀条件为日间高糖图文、体重上升趋势与控糖目标同时命中。周五被动分支 `passive_decision.suppression_reason=sleep_dnd`。主动游戏图文同时满足深夜、清醒发布、静息、信号有效、心率 +2 档、至少连续三晚短睡和至少 300 分钟睡眠债，实测近三晚均睡 288 分钟，滚动睡眠债约 417 分钟。

## 首页主动伴聊

客户端主动发送以下请求，按事件读取 SSE，只有 `text_delta.text` 进入口语播报。识别到红旗风险时沿用原有安全优先级，访客隔离主人的体征和记忆。

```json
{"content":"刚在手表呼完气好点儿了，但马上上台汇报还是心里发虚…","trigger_source":"home_voice","is_demo":true,"client_time":"2026-12-14T08:50:00+08:00"}
```

`HealthContextAssembler` 读取 L1 活跃段、时段基线、睡眠、体脂秤实测趋势、已完成的最近一次练习和记忆。相关事实进提示词。精确指标、事件和证据 ID 保存在 `health_basis`，其中 `breathing.hr_delta_bpm` 是前减后。没有已完成的呼吸记录时不会编造回落。林澈剧本未显式提供时间时，下午犯困用最后一个完整下午，近况用周五凌晨的剧情截止时点。显式时间优先，实际用户使用实际时间。

- 会前问题实测召回心率从 114 降到 82、周五精读完 4 篇论文、周六和师兄对过 PPT 思路。回复建议从最熟悉的一页开始讲。
- 下午困倦想喝全糖奶茶，回复自然提到三天平均睡不到五个小时、两周涨了 1.8 公斤、想稳住血糖血脂，建议先喝无糖茶或眯二十分钟。
- 询问近期状态时结合短睡与体重变化，给出当晚留半小时休息的建议。三问均核对了 3～4 句、80～130 字及后台术语过滤。

已配置模型时，主动聊天允许调用模型流式接口。带健康依据的聊天和 `home_voice` 先收齐正文核对口语规则，再按句发送 SSE，避免分片间的技术词漏入播报。代价是首句等待模型正文完成。模型超时、输出不合规或未配置时使用本地事实组织口语。生活图文只调用情境识别和手表决策。

## 验证记录

在 `backend/` 下执行，Python 环境已安装后端依赖、pytest 和 pytest-asyncio。

```powershell
python -X utf8 -m pytest --import-mode=importlib -q -o asyncio_default_fixture_loop_scope=function tests ../ai-workflows/algorithm-collab/tests ../ai-workflows/algorithm-collab/kernel_a/tests/test_kernel_a.py ../ai-workflows/tests --tb=short
```

| 检查 | 实测结果 |
|---|---|
| 联合回归 | **110 passed in 16.72s**，含原 100 项及 10 个新增用例。更新了会前新文案断言。Kernel A 冻结签名测试沿用原版。 |
| 双链路 E2E | 共 17 项，计入 110。覆盖数据库零自动消息、用户隔离、主动和被动夜间、WS 双端、轮询、幂等、两种时长、报告回写、跨用户访问、撤销、模拟在线流式回复及跨片术语降级。 |
| 局域网启动 | 实际用 `--host 0.0.0.0 --port 18472`。同机访问 `127.0.0.1` 与网卡 `<YOUR_LAN_IP>` 的 `/health` 均 200，未登录访问受保护路由均 401。现场 IP 和端口以新配网结果为准。 |
| Chrome 与真实 HTTP | 隔离 SQLite、Uvicorn 18471。验证灌库、四项配网字段和复制反馈、四幕、查看详情、上传自定义配文与样图、三条主动提问及依据。网页观察窗口为 1440×900 与 375×810。 |
| 计时与写回 | 数据库 `accepted` 到 `completed` 间隔约 60.02 秒、6.02 秒。两次均 +32，快进单独标注并记录 6 秒。 |
| 硬件模拟器 | `mock_esp32_watch.py` 的 HTTP 与 WS 各实跑三幕。两次会前练习均完成 60 秒，反馈 helpful、权重 +0.15。两种传输各有两次图文确认 dismissed。处理后轮询为空。 |
| 代码检查 | 本轮健康服务、路由、模拟器、字库脚本、口语与干预相关文件通过 Ruff。`node --check`、`git diff --check` 通过。 |

**尚待实物验收**　此次使用本机网卡、真实 HTTP、浏览器和软件模拟器。圆屏固件的编译烧录、热点跨设备通信、圆边裁字和设备字库显示由接手同学验证。麦克风采音、扬声器实际发声及带生产 Key 的外部模型调用未实测。在线模型分支采用 MockTransport，离线语音提问用浏览器文字入口和预设问题验证。
