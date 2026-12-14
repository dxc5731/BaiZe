# BaiZe Android

**快速看相册**　使用 Android Studio 打开本目录，在 Build Variants 里选 `journalDemo` 并运行。首次进入即有 45 张照片和 9 篇中文手账。详见[执笔随记图文教程与数据来源](docs/journal/README.md)。

Kotlin + Jetpack Compose 壳 + WebView 特色页。当前提供：
- 底部五栏导航：伴聊 / 星野 / 执笔随记 / 灵境 / 洞天
- 灵境对话页：输入、消息列表、Mock SSE 流式回复（可接入真实 SSE）
- 星野 / 识人卷 WebView 占位页
- WebViewBridge 通信骨架
- Retrofit/OkHttp 网络层，已挂载 JWT Authorization 拦截器（TokenManager）
- REST 接口按统一响应包装 `{code, data, msg}` 解析

## 日常启动

电脑和手机先连同一个热点。在仓库根目录执行：

```powershell
python app-android/dev.py --hotspot
```

首次启动会自动安装后端依赖并建立本地数据库，需要 Python 3.10 或以上。以后运行同一条命令即可，账号和记录随本地数据库保留。终端打印 `Phone on the same hotspot` 后，在白泽登录页点「后端地址」，填入该行的地址并保存。首次可以点「初见结契」创建联调账号。之后只需启动后端并打开 App，换热点或电脑 IP 变化时再更新地址。终端保持打开，按 `Ctrl+C` 停止服务。

只用 Android Studio 模拟器时，运行 `python app-android/dev.py`，然后打开 `app-android` 并运行 App。默认地址为 `http://10.0.2.2:8000`。若 App 记住了其他地址，可在登录页的「后端地址」切回默认。

## 连不上时

- 用手机浏览器打开终端打印的地址并在末尾加 `/health`。看到 `{"status":"ok"}` 后，再用同一地址登录 App。
- 若脚本选错网卡，在电脑用 `ipconfig` 查热点网卡的 IPv4，再运行 `python app-android/dev.py --hotspot <电脑IPv4>`。若电脑能访问、同热点手机访问超时，请检查 Windows 防火墙是否允许当前热点的入站连接，以及热点是否启用了设备隔离。
- 若提示端口被占用，关闭旧后端，或运行 `python app-android/dev.py --hotspot --port 8010`，再按终端打印的端口连接。
- 检查已有后端可运行 `python app-android/dev.py --check <后端地址>`。命令检查 `/health` 和星野接口的登录要求。用测试后端走完整链路可执行 `python scripts/smoke_star_save.py --base-url <后端地址>/api/v1/`。

## 通信契约

- 普通 REST 走 `ConversationApi` / `AuthApi`，返回 `ApiResponse<T>`，仓库层统一解包 `.data`。
- 对话流式回复走 `ConversationApi.sendMessageStream`，后端返回 `text/event-stream`；客户端按 `event:` / `data:` 逐行解析为 `SseEvent`。
- 接口字段与后端保持蛇形命名（`@SerializedName`），时间为 ISO 8601 字符串，不再使用 Long 时间戳。

## 骨架边界

- 对话回复当前是本地 Mock 流式文本，未真正调用后端 SSE。
- 星野 / 识人卷 WebView 页仅为占位，星图与画像渲染待补。
- 本地持久化暂用内存，后续接 Drift/SQLite。
- 桌搭状态、WSS 联动尚未接入。
