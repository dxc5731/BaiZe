# 白泽 ESP32 圆屏接入任务书与 AI 烧录交接

**接手人负责圆屏内的内容呈现和固件联调。** 目前确认的硬件只有一块圆形屏幕。具体分辨率、驱动库、偏移、引脚和可用内存以你手上能点亮屏幕的工程为准。屏内视觉由你决定。本次交付到屏幕内为止，外壳、表带、手机界面、外部灯效均不在任务范围。

## 先打通最小闭环

1. 先跑原工程，记录开发板型号、屏幕驱动、逻辑宽高、方向、圆心、可见半径、构建与烧录命令。复用原工程已经调通的初始化。仓库里的网页供后端联调用，网页矩形预览的 240×280 仅是旧模拟尺寸。**圆屏像素直径待真机确认**。
2. 用下文三份真实响应做离线输入。把 `data.popup_payload` 中的体征栏、标题、正文、来源与原因、可选动作文字完整呈现。按 UTF-8 实际字宽换行，在圆形裁切后逐行检查第一字、末字和底部内容。显示顺序、留白、颜色和翻页形式由你定。
3. 连同一 Wi-Fi，先用 HTTP 轮询。新 `event_id` 只切入一次。重复返回相同 ID 时保留当前阅读进度。`data: null` 表示当前没有待显示事件。运行时只接收结构化文字，照片、模型调用、用户身份令牌、长期记忆与健康判断都留在后端。
4. **纯显示版先验收三条提醒及静默场景。** 当前没有确认触摸、按键、马达、灯或心率传感器。正文和详情都要有无需操作即可读到的路径，例如本地定时翻页。动作名可用作信息提示。无需增加硬件，禁止把读到弹窗或阅读超时记成用户已确认、已完成练习。
5. 交回可构建的工程、实际编译烧录命令、板型和库版本、三幕圆屏实拍，以及一次同 ID 连续轮询的串口记录。日志遮掉密钥。若只完成离线显示，在记录里写清楚实测到了哪一步。

## 三分钟连上后端

在已有 Python 和依赖的笔记本上，从 BaiZe 仓库根目录操作。初次运行会准备虚拟环境并迁移本地 SQLite。

```powershell
python app-android/dev.py --host 0.0.0.0
```

1. 手机开 2.4 GHz 热点，让笔记本和 ESP32 同时加入，或两者接入同一可互访 Wi-Fi。ESP32 用固件现有方式填写 Wi-Fi 名和密码。后端只负责提供服务器地址和设备绑定凭证。
2. 电脑打开 [联调台](http://127.0.0.1:8000/demo/watch-stage)，点“一键灌库”，再点“ESP32 硬件配网凭证 → 一键复制”。保留这个页面和当前账户。重灌会重置该账户的演示历史，同一账户复用设备。浏览器新会话如注册了新账户，需要重新取值。
3. 将这四项复制到固件本地配置，头名称带连字符，可在 C++ 里分别用 `DEVICE_ID`、`DEVICE_KEY` 保存变量。`SERVER_IP` 填笔记本网卡的 IPv4，`PORT` 默认 8000。用另一台同网设备访问 `http://<SERVER_IP>:<PORT>/health` 检查连通性。

```text
SERVER_IP=<电脑在该热点下的 IPv4>
PORT=8000
X-Device-Id=<整行等号后的设备 ID>
X-Device-Key=<整行等号后的设备密钥>
```

若自动选择了虚拟网卡，用 `python app-android/dev.py --hotspot 192.168.1.23` 替换为笔记本实际 IPv4 后重启。若热点隔离客户端，换可互访的网络。Windows 拦截时在管理员 PowerShell 放行本地子网的 TCP 8000，改端口时同步修改规则。

```powershell
New-NetFirewallRule -DisplayName "BaiZe ESP32 TCP 8000" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8000 -RemoteAddress LocalSubnet
```

浏览器通过登录态请求 `GET /api/v1/interventions/esp32/pairing-info`，或从 `POST /api/v1/interventions/demo/linche/seed` 的 `data.pairing` 取得同一组参数。固件只使用两个设备头。请把密钥放在本机配置，避免写入共享源码或截图。

## 四幕怎么验

| 网页操作 | 圆屏应出现的内容 | 验收关注点 |
|---|---|---|
| 周六 19:15 操场慢跑 | 保持待机 | 后端静默，清空待处理事件后 poll 为空。空响应本身无法推出心率或运动状态。只有已有运动来源或本地演示输入时才显示“HR 128 \| 慢跑中”“运动习惯时段 · 静默免打扰”。 |
| 周一 08:50 会前 | 会前先稳一下，HR 114，HRV 19ms | 34 字正文，详情含基线 66 和周一组会。论文与师兄的准备记录留给首页主动聊天。 |
| 周三 15:30 奶茶蛋糕 | 甜食浅尝提醒，14d +1.8kg | 35 字正文，详情含控糖记忆。无呼吸引导。 |
| 周五 01:45 深夜游戏 | 夜深早点睡啦，HR 108，均睡 4.8h | 35 字正文。主动晒图确认清醒才触发，单纯夜间监测保持免扰。 |

每次选新幕都先看圆屏，避免同时点网页上的动作消耗事件。网页右下“首页主动语音伴聊”走手机会话，圆屏无需显示其回复。测试时可用下文的真实 JSON 独立复现每幕。

## HTTP 主链路

`GET /api/v1/interventions/esp32/poll` 每 1～1.5 秒一次，推荐 1200 ms。以下为报文模板，尖括号内都替换成配网结果。HTTP/1.1 请求末尾有空行。POST 由 HTTP 库计算请求体字节长度。

```http
GET /api/v1/interventions/esp32/poll HTTP/1.1
Host: <SERVER_IP>:<PORT>
X-Device-Id: <DEVICE_ID>
X-Device-Key: <DEVICE_KEY>
Accept: application/json
```

用 UTF-8 解析完整响应，仅 HTTP 200 且 `code == 0` 为业务成功。服务器从当前用户近五分钟创建、可展示的事件里返回最新一条。poll 会自动将 `decided` 置为 `delivered`，显示中的 `delivered` 或 `shown` 可重复返回。去重用 `data.event_id`，回复路径也使用它。服务端按事件创建时间判断五分钟窗口，剧本里的星期和钟点供剧情使用。

### 空轮询

```json
{
  "code": 0,
  "data": null,
  "msg": ""
}
```

### 组会前提醒

```json
{
  "code": 0,
  "data": {
    "event_id": "b8c833fd-678b-5656-955f-0b96712ccfdf",
    "popup_payload": {
      "popup_id": "b8c833fd-678b-5656-955f-0b96712ccfdf",
      "fullscreen": true,
      "priority": "normal",
      "vibrate_mode": "gentle_double",
      "star_color_hex": "#D9822B",
      "top_status_line": "HR 114 | HRV 19ms",
      "title": "会前先稳一下",
      "primary_text": "快到九点组会了吧？看你静息心跳升得有点急，先跟我慢呼吸一分钟稳稳神。",
      "scroll_detail_text": "[演示数据]静息心率114高于晨间基线66，结合周一9点组会记忆触发。",
      "buttons": [
        {
          "button_id": "start_breathing",
          "label": "呼吸1分钟",
          "role": "primary",
          "action": "start_breathing"
        },
        {
          "button_id": "snooze",
          "label": "稍后",
          "role": "secondary",
          "action": "snooze"
        }
      ],
      "breathing_guide": {
        "duration_sec": 60,
        "inhale_sec": 4,
        "hold_sec": 2,
        "exhale_sec": 4,
        "cycles": 6,
        "phase_texts": [
          "吸气 4秒",
          "屏息 2秒",
          "慢呼 4秒"
        ]
      }
    },
    "is_demo": true
  },
  "msg": ""
}
```

### 奶茶蛋糕图文

```json
{
  "code": 0,
  "data": {
    "event_id": "819d706d-8b58-5f68-8204-3089a9d94c10",
    "popup_payload": {
      "popup_id": "819d706d-8b58-5f68-8204-3089a9d94c10",
      "fullscreen": true,
      "priority": "normal",
      "vibrate_mode": "gentle_double",
      "star_color_hex": "#D9822B",
      "top_status_line": "14d +1.8kg | 控糖期",
      "title": "甜食浅尝提醒",
      "primary_text": "刚看你晒了奶茶蛋糕，近两周体重涨了1.8kg，控糖期浅尝几口解馋就好。",
      "scroll_detail_text": "[演示数据]识别高糖饮食图文，关联14天体重+1.8kg与体检控糖记忆。",
      "buttons": [
        {
          "button_id": "acknowledge",
          "label": "记下了",
          "role": "primary",
          "action": "acknowledge"
        },
        {
          "button_id": "snooze",
          "label": "稍后",
          "role": "secondary",
          "action": "snooze"
        }
      ],
      "breathing_guide": null
    },
    "is_demo": true
  },
  "msg": ""
}
```

### 深夜排位图文

```json
{
  "code": 0,
  "data": {
    "event_id": "5138b956-6ed3-5503-bddc-4297e1f2f803",
    "popup_payload": {
      "popup_id": "5138b956-6ed3-5503-bddc-4297e1f2f803",
      "fullscreen": true,
      "priority": "normal",
      "vibrate_mode": "gentle_double",
      "star_color_hex": "#4A7C59",
      "top_status_line": "HR 108 | 均睡4.8h",
      "title": "夜深早点睡啦",
      "primary_text": "这局打得心跳都到108了，你连熬三天平均才睡不到5小时，赢完快去睡吧。",
      "scroll_detail_text": "[演示数据]深夜发游戏图文确认未眠，静息心率108且近3日均睡4.8小时。",
      "buttons": [
        {
          "button_id": "acknowledge",
          "label": "这就睡",
          "role": "primary",
          "action": "acknowledge"
        },
        {
          "button_id": "snooze",
          "label": "稍后",
          "role": "secondary",
          "action": "snooze"
        }
      ],
      "breathing_guide": null
    },
    "is_demo": true
  },
  "msg": ""
}
```

## 可选动作链路与对照测试

屏幕本身只负责展示。若已有输入来源，由其显式选择动作。没有输入时可在电脑用网页或模拟器完成动作闭环。下文的回执供有输入的固件和联调工具共用。网页代点后的结果回给发起请求的客户端，普通 poll 不提供远程按键、呼吸进度或已完成结果。要在纯圆屏验证呼吸状态，可主动运行本地演示用例并输入下方回包。

```http
POST /api/v1/interventions/<event_id>/action HTTP/1.1
Host: <SERVER_IP>:<PORT>
X-Device-Id: <DEVICE_ID>
X-Device-Key: <DEVICE_KEY>
Content-Type: application/json
Accept: application/json
```

下列均为隔离演示账户的 HTTP 实测。UUID 仅用于对照本页报文，实机取刚收到的值。点按钮时发送 `buttons[i].action`，中文 `label` 仅作展示。每份请求下方是同一次响应。

### 呼吸1分钟

`POST /api/v1/interventions/b8c833fd-678b-5656-955f-0b96712ccfdf/action`

请求体

```json
{
  "action": "start_breathing"
}
```

HTTP 200 响应体

```json
{
  "code": 0,
  "data": {
    "event_id": "b8c833fd-678b-5656-955f-0b96712ccfdf",
    "status": "accepted",
    "hr_delta_bpm": null,
    "weight_delta": null,
    "duration_sec": null,
    "feedback_result": null
  },
  "msg": ""
}
```

### 完成呼吸，114 → 82 bpm

`POST /api/v1/interventions/b8c833fd-678b-5656-955f-0b96712ccfdf/action`

请求体

```json
{
  "action": "breathing_completed",
  "duration_sec": 60,
  "pre_hr_bpm": 114,
  "post_hr_bpm": 82,
  "feedback_result": "helpful"
}
```

HTTP 200 响应体

```json
{
  "code": 0,
  "data": {
    "event_id": "b8c833fd-678b-5656-955f-0b96712ccfdf",
    "status": "completed",
    "hr_delta_bpm": 32,
    "weight_delta": 0.15,
    "duration_sec": 60,
    "feedback_result": "helpful",
    "completion_text": "心率从114缓到82啦，身体稳住了。还紧张的话来首页跟我语音聊聊。"
  },
  "msg": ""
}
```

### 记下了

`POST /api/v1/interventions/819d706d-8b58-5f68-8204-3089a9d94c10/action`

请求体

```json
{
  "action": "acknowledge"
}
```

HTTP 200 响应体

```json
{
  "code": 0,
  "data": {
    "event_id": "819d706d-8b58-5f68-8204-3089a9d94c10",
    "status": "dismissed",
    "hr_delta_bpm": null,
    "weight_delta": null,
    "duration_sec": null,
    "feedback_result": null
  },
  "msg": ""
}
```

### 这就睡

`POST /api/v1/interventions/5138b956-6ed3-5503-bddc-4297e1f2f803/action`

请求体

```json
{
  "action": "acknowledge"
}
```

HTTP 200 响应体

```json
{
  "code": 0,
  "data": {
    "event_id": "5138b956-6ed3-5503-bddc-4297e1f2f803",
    "status": "dismissed",
    "hr_delta_bpm": null,
    "weight_delta": null,
    "duration_sec": null,
    "feedback_result": null
  },
  "msg": ""
}
```

### 稍后（另一次甜食提醒）

`POST /api/v1/interventions/2b583bf2-8387-52dd-ac2c-3b87886264ed/action`

请求体

```json
{
  "action": "snooze"
}
```

HTTP 200 响应体

```json
{
  "code": 0,
  "data": {
    "event_id": "2b583bf2-8387-52dd-ac2c-3b87886264ed",
    "status": "dismissed",
    "hr_delta_bpm": null,
    "weight_delta": null,
    "duration_sec": null,
    "feedback_result": null
  },
  "msg": ""
}
```

### 回执与重试

- 开始呼吸得到 `accepted`，随后该事件退出待展示轮询。此时本机保留 `event_id` 和引导参数直至完成。`acknowledge` 和 `snooze` 都返回 `dismissed`，稍后没有固定重推时间。相同回执重试按原值发送，已完成时变更心率或反馈会返回 409。
- 正式练习为 60 秒，心率差等于练习前减练习后。`feedback_result` 可传 `helpful`、`no_effect`、`unwell`。示例 114 → 82 和 `helpful` 是明确的演示输入。实测域只传真实采集和反馈，纯显示屏缺少实测值时不提交该完成事件。网页的 `demo_fast_forward=true` 搭配 `duration_sec=6` 仅供演示。
- 连接超时按 1、2、4、8 秒退避，恢复后续用同一个待确认事件。401 检查两个设备头，403 检查绑定，404 检查事件所属账户或是否重灌，409 停止重复操作并重新轮询，422 核对按钮、时长与心率。断线、解析失败和空响应分别处理，避免空包覆盖正在进行的本地练习。

## 屏内状态与输入边界

以下只约定数据和行为。四个逻辑阶段中，提醒分为正文与详情两个阅读状态。圆形屏幕的排版、翻页和可视范围由接手同学在原板上决定。

| 状态 | 输入与行为 | 离开条件 |
|---|---|---|
| `IDLE_WATCHFACE` | 复用本机待机内容，后台继续轮询 | 新事件进入正文 |
| `POPUP_MAIN` | 展示 `top_status_line`、`title`、`primary_text`，呈现可选动作含义。只处理 `fullscreen=true` | 无输入时自动提供详情阅读机会。新事件按 ID 替换。 |
| `POPUP_DETAIL` | 展示完整 `scroll_detail_text`，保留 [演示数据] 或 [设备实测] | 可返回正文。纯展示读完可回待机，记住已展示 ID，无需生成点击。 |
| `BREATHING_60S` | 仅显式选择呼吸或主动运行演示测试后进入。按 `breathing_guide` 做六轮文字节拍。 | 完成后读取回执或离线测试输入 |
| `BREATHING_DONE` | 使用 `completion_text`，显示 3 秒 | 回待机 |

用单调时钟差值计算节拍。每轮前 4 秒吸气，接着 2 秒屏息，最后 4 秒慢呼。按剩余秒数刷新文字，共 60 秒。仅演示数据可使用 `round(114 - 32 * elapsed / 60)`，结束时固定为 82。网络处理与计时互相独立。`breathing_guide=null` 直接跳过呼吸逻辑。

触摸、按键只作为已有输入的可选映射。若原板支持触摸，点主次动作、滑动翻页。若已有双键，主键短按确认，次键短按稍后，次键长按翻页并消耗本次短按。已有三键时独立第三键翻页。遇单按钮只展示该动作。`priority=critical` 的安全卡优先读，按返回的 `remeasure` 动作处理。`vibrate_mode`、`star_color_hex` 和 `command.light` 都无需外设才能完成本次圆屏验收。

## WebSocket 备选通道

连接 `ws://<SERVER_IP>:<PORT>/api/v1/device/ws?device_id=<DEVICE_ID>`，握手头带 `X-Device-Key: <DEVICE_KEY>`。HTTP 与 WS 二选一即可。连接成功可发送以下消息。

```json
{"type":"device.hello","payload":{"firmware_version":"esp32-round-screen-v1"}}
```

以下为按实际网关结构构造的示例。`command_id` 和 `expires_at` 每次由服务端生成，命令默认 30 秒有效。`payload` 与 HTTP 的 `data` 相同。

```json
{
  "type": "command.watch_popup",
  "command_id": "92a2cd73-1fc3-46ad-a782-407c448bb10c",
  "expires_at": "2026-12-19T10:46:41+00:00",
  "payload": {
    "event_id": "5138b956-6ed3-5503-bddc-4297e1f2f803",
    "popup_payload": {
      "popup_id": "5138b956-6ed3-5503-bddc-4297e1f2f803",
      "fullscreen": true,
      "priority": "normal",
      "vibrate_mode": "gentle_double",
      "star_color_hex": "#4A7C59",
      "top_status_line": "HR 108 | 均睡4.8h",
      "title": "夜深早点睡啦",
      "primary_text": "这局打得心跳都到108了，你连熬三天平均才睡不到5小时，赢完快去睡吧。",
      "scroll_detail_text": "[演示数据]深夜发游戏图文确认未眠，静息心率108且近3日均睡4.8小时。",
      "buttons": [
        {
          "button_id": "acknowledge",
          "label": "这就睡",
          "role": "primary",
          "action": "acknowledge"
        },
        {
          "button_id": "snooze",
          "label": "稍后",
          "role": "secondary",
          "action": "snooze"
        }
      ],
      "breathing_guide": null
    },
    "is_demo": true
  },
  "priority": "normal"
}
```

收到有效命令立即回送传输确认，重复命令也按 ID 去重。联动消息 `command.light` 会带独立 `command_id` 和 `payload.color`、`payload.star_color_hex`，只回传输确认即可。两种传输方式共用 `event_id` 去重。WS 断线重连后可用 HTTP 补查。

```json
{
  "type": "command_ack",
  "command_id": "92a2cd73-1fc3-46ad-a782-407c448bb10c"
}
```

有实际操作时发送 `watch.popup_action`。开始或完成呼吸时，将上方 HTTP 动作请求体的所有字段与 `event_id` 放进 `payload`。

```json
{
  "type": "watch.popup_action",
  "message_id": "watch-42",
  "payload": {
    "event_id": "5138b956-6ed3-5503-bddc-4297e1f2f803",
    "action": "acknowledge"
  }
}
```

业务确认 `watch.ack` 回显 `message_id`，其 `payload` 对应 HTTP 成功结果的 `data`。失败时 `watch.error` 带 `code` 及 `message_id`。

```json
{
  "type": "watch.ack",
  "message_id": "watch-42",
  "payload": {
    "event_id": "5138b956-6ed3-5503-bddc-4297e1f2f803",
    "status": "dismissed",
    "hr_delta_bpm": null,
    "weight_delta": null,
    "duration_sec": null,
    "feedback_result": null
  }
}
```

## 字库交付

在仓库根目录运行 `python -X utf8 scripts/health_simulator/watch_glyphs.py`。脚本扫描内置弹窗、习惯主题、呼吸引导、完成提示、待机和联调文字，保守多收少量状态用字。下面可直接复制到 UTF-8 字符文件，分别取三段标签下面的那一行，ASCII 行从空格开始。库支持字符范围时，ASCII 可直接用 `0x20-0x7E`。

```text
han (408)
一七三上下不与且两个中主九习了争事二于五人仅从以件休会传估位住体作你佩例依保债值倾偏做停健傍儿允兄先免入全八六共关写冲准凌减几分切划刚利别到制前务动医十升午半即压去及反发取口另叫召可合同后吗否吧听吸周呼和品啦器四回图在场均坐域基处备复夜天失奶好如始字存安完定实察对小尝就尽局屏己已师希常幕平并幻库开异式张弹当录待很得心忆快态思急息惯想意感愿慢戏成我或戴户手才打扰找把报拜拟择持指换据排接控推提操支收改放救数整文新日早时明星是显晒晚晨景有服朗望期未本机束来松林果查标核检模次歇止正此步段气氧求汇没泳泽活浅测浏消涨深游滑演澈灌灯点熬片状率球理甜用由电留白的盘目直看眠睡知确示礼神秒称稍稳窗立竞端第等答算精糕糖紧累约线练组终经绑结给绪续绷缓缩网翻考聊联胜能自若茶蛋血行表要观览觉解触计认记讲许论设评识试话该语说请读败赢跑跟路跳身轮轻载输辩达过运近返还这进连送适选道都醒重量钟锁键闭问间阅阈降零需静面音页预食饮馈馋首骑高黑默
punctuation (12)
，。！？、：；（）【】·
ascii (95)
 !"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\]^_`abcdefghijklmnopqrstuvwxyz{|}~
```

使用支持简体中文的字源，通过现有字体工具或 LVGL `lv_font_conv` 的 `--symbols` 导入汉字与标点，保留原库所需编码。逐个码点解码，避免按字节截断。协议上限分别为体征栏 24、标题 8、正文 40、详情 60、按钮 1～2 个且每个最多 6 字。字符数与 UTF-8 字节数不同，给字符串留终止符，用解析库检查响应是否截断。新增任意自定义主题或本机待机词时，把新增字合并进字符文件再构建。三幕数据中请重点检查“澈、稳、馋、缓”、中英文标点、竖线、加号和小数点。

## 可直接交给固件 AI 的提示词

```text
请先阅读这份交接文档，扫描我当前 ESP32 工程的构建系统、开发板型号、已调通的圆屏驱动
（TFT_eSPI / LVGL / LovyanGFX / U8g2 或其他）、逻辑分辨率、屏幕偏移、引脚、驱动版本和内存。
保留原屏幕初始化、总线及已有输入驱动，只在圆屏可见区域内工作。由接手同学决定屏内视觉。
目前只有圆屏得到确认。以纯显示为默认运行方式，所有文字无需触摸就能依次读完。
先把文中的空响应和三幕 HTTP JSON 作为离线样例验证解析和字库，再接 Wi-Fi 和 HTTP。
从本地配置读取 SSID、密码、SERVER_IP、PORT、DEVICE_ID 和 DEVICE_KEY，密钥不打印。
每 1200 ms 非阻塞轮询，校验 code、data、event_id 和 popup_payload，按事件去重，掉线退避。
执行文中的待机、提醒正文和详情、呼吸、完成状态约定。勿将浏览器模拟尺寸写死到圆屏上。
如果原工程已有输入，按实际输入转发动作，支持 60 秒 4/2/4 六轮文字呼吸和完成回执。
无输入时用独立的本地测试入口验证呼吸与完成文字。禁止把页面展示自动记成用户确认，
禁止把模拟心率写入实测域。演示样例 114 到 82，完成反馈显示三秒，随后回待机。
核对字体子集、圆形边缘裁切、事件重试、无网络和空数据。给出工程文件、编译与烧录命令、
实际构建输出、固件大小和真机验收步骤。缺硬件参数时先列出未确认项，禁止猜测接线或引脚。
```
