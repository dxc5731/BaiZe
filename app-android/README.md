# BaiZe Android（骨架）

Kotlin + Jetpack Compose 壳 + WebView 特色页。当前提供：
- 底部四栏导航：灵境 / 星野 / 识人卷 / 洞天
- 灵境对话页：输入、消息列表、Mock SSE 流式回复（可接入真实 SSE）
- 星野 / 识人卷 WebView 占位页
- WebViewBridge 通信骨架
- Retrofit/OkHttp 网络层，已挂载 JWT Authorization 拦截器（TokenManager）
- REST 接口按统一响应包装 `{code, data, msg}` 解析

## 打开方式

1. 用 Android Studio 打开 `app-android` 目录。
2. 等待 Gradle Sync（首次会自动下载依赖）。
3. 启动后端（见 `backend/README.md`）。
4. 运行到模拟器。

## 后端地址

`ApiClient.BASE_URL` 默认 `http://10.0.2.2:8000/`，这是 Android 模拟器访问宿主机的地址。真机调试时改为局域网 IP。

## 通信契约

- 普通 REST 走 `ConversationApi` / `AuthApi`，返回 `ApiResponse<T>`，仓库层统一解包 `.data`。
- 对话流式回复走 `ConversationApi.sendMessageStream`，后端返回 `text/event-stream`；客户端按 `event:` / `data:` 逐行解析为 `SseEvent`。
- 接口字段与后端保持蛇形命名（`@SerializedName`），时间为 ISO 8601 字符串，不再使用 Long 时间戳。

## 骨架边界

- 对话回复当前是本地 Mock 流式文本，未真正调用后端 SSE。
- 星野 / 识人卷 WebView 页仅为占位，星图与画像渲染待补。
- 本地持久化暂用内存，后续接 Drift/SQLite。
- 桌搭状态、WSS 联动尚未接入。
