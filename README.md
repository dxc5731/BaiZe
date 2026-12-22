# 灵兽白泽（BaiZe）

灵兽白泽是一个结合嵌入式桌搭、圆屏手表界面和 Android App 的多模态陪伴原型。设备负责收音、显示、触摸和传感器采样，网关处理实时语音和设备消息，后端运行对话等工作流并同步设备与 App 的状态。

## 源码目录

| 目录 | 内容 |
| --- | --- |
| `layer1_firmware` | 幻尔 ESP32-S3 V1.1 固件，含 ESP-SR 唤醒、LVGL 界面、摄像头、传感器、TF 卡和桌搭／手表状态机 |
| `layer2_gateway` | FastAPI 实时网关，含 Opus、SenseVoice、流式 TTS、图片筛选拼接、声纹／人脸识别及设备桥接 |
| `backend` | FastAPI 后端、SQLite／PostgreSQL 数据层、Alembic 迁移、App REST／SSE 接口与设备 WebSocket |
| `ai-workflows` | 对话、凝星归档、用户画像、主动关怀、每日灵签、报告六类工作流的提示词、算法和知识条目 |
| `app-android` | Kotlin／Jetpack Compose 客户端，含伴聊、执笔随记、星野、灵境、洞天和设备结契 |

主要链路为 ESP32 ⇄ L2 `/ws/baize` ⇄ L3，Android 直接连接 L3。设备支持语音唤醒与打断、多模态看图、主人／访客区分、口头改唤醒词和音色、五音伴眠、4-7-8 呼吸、表盘和待办卡片。配对后可同步配置、轻戳、提醒与星野数据。体征与关怀功能用于课程原型演示。

## 1. 启动 L3 后端

以下命令使用 Windows PowerShell。建议使用 Python 3.11～3.13，并将源码解压到较短的英文路径。仅体验 Android 或接口时，启动 L3 即可。

```powershell
cd backend
python -m venv .venv
$L3Python = './.venv/Scripts/python.exe'
& $L3Python -m pip install -r requirements.txt
Copy-Item .env.example .env
& $L3Python -m alembic upgrade head
& $L3Python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

启动后可打开 `http://127.0.0.1:8000/health` 和 `http://127.0.0.1:8000/docs`。数据库会在本地生成，首次启动自动导入动作卡。可以直接注册演示账号，无需导入旧库。从手机或实板访问时，将 `--host` 改为 `0.0.0.0`，并使用电脑的局域网 IPv4。调试接口仅供可信局域网实验。

默认使用离线共情内核。要启用云端文本和看图，在启动后端的终端设置 `DASHSCOPE_API_KEY`（或 `BAIZE_LLM_PRIMARY_API_KEY`），并按服务商开通情况设置 `BAIZE_LLM_PRIMARY_MODEL`、`BAIZE_LLM_VISION_MODEL`。模型参数由后端进程环境读取。连接真机前，把 `backend/.env` 中的 `JWT_SECRET`、`DEVICE_SERVICE_KEY` 和 `DEVICE_PROVISION_KEY` 改成各自生成的随机值，并在启动 L3 的终端也设置同值的 `DEVICE_SERVICE_KEY`。可以用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 逐个生成。

如需手机 App 本地语音转写，安装 `sherpa-onnx`，并将 `BAIZE_ASR_MODEL_DIR` 指向含 `model.int8.onnx` 和 `tokens.txt` 的 SenseVoice 模型目录。生成高级电影动效时，在 `backend/motion` 运行 `npm.cmd ci` 安装可选渲染依赖。

## 2. 构建并连接 Android App

使用 JDK 17 和 Android SDK Platform 34。用 Android Studio 打开 `app-android` 并运行 `debug`，或从源码目录执行：

```powershell
cd app-android
./gradlew.bat assembleDebug
```

APK 路径为 `app/build/outputs/apk/debug/app-debug.apk`，支持 Android 7.0（API 24）及以上。启动 App 后在登录页的“后端地址”填入：

- Android 官方模拟器使用 `http://10.0.2.2:8000`。
- 手机真机使用 `http://<电脑局域网IPv4>:8000`，与电脑在同一网络。

保存地址后注册账号，进入伴聊或写一条随记，即可验证服务和本地持久化。

## 3. 启动 L2 网关

另开终端，从源码目录执行。真实设备联调时，将下列两个密钥设置为与 L3 一致的值，`BAIZE_WS_TOKEN` 使用单独生成的随机值。

```powershell
cd layer2_gateway
python -m venv .venv
$L2Python = './.venv/Scripts/python.exe'
& $L2Python -m pip install -r requirements.txt
$env:BAIZE_L3_BASE_URL = 'http://127.0.0.1:8000'
$env:DEVICE_SERVICE_KEY = '<与 L3 相同的服务密钥>'
$env:DEVICE_PROVISION_KEY = '<与 L3 相同的配对密钥>'
$env:BAIZE_WS_TOKEN = '<自定义网关令牌>'
& $L2Python -m uvicorn app.main:app --host 0.0.0.0 --port 8765
```

通过 `http://127.0.0.1:8765/health` 检查网关，通过 `http://127.0.0.1:8765/screen` 查看实板投屏。WebSocket 使用 TCP 8765，投屏帧默认使用 UDP 8766。

网关默认关闭抓拍图、认主调试帧和麦克风调试录音的落盘。确有本机排查需要时，启动前显式设置 `BAIZE_ENABLE_DEBUG_CAPTURE=1`。此设置只控制调试副本，已授权的业务上传和认主样本仍按产品流程处理。

模型文件在运行环境中安装。SenseVoice 可由网关按需下载，也可执行 `& $L2Python -c "from app.sensevoice_asr import ensure_sensevoice_model; ensure_sensevoice_model()"` 提前下载。需要声纹／人脸认主时，可执行 `& $L2Python -c "from app.biometric_auth import ensure_biometric_models; ensure_biometric_models()"`，并将 `BAIZE_DEFAULT_DEVICE_ID` 设为实板 MAC，以便网关启动时同步该设备的认主样本。样本可通过 App 录入。在线 TTS 需要网络，启动时可使用随附的离线兜底提示音。

## 4. 构建固件并连接实板

使用 ESP-IDF v5.4.4 与幻尔 ESP32-S3 V1.1（16 MB Flash、8 MB PSRAM、ST7789／FT6206 屏）。在已激活 ESP-IDF 的终端中，从源码目录进入 `layer1_firmware`。把以下配置追加到本机的 `sdkconfig.defaults`，使用自己的 2.4 GHz Wi-Fi 和电脑地址，Token 与 L2 一致。Wi-Fi 也可通过屏幕显示的临时热点进行配网。

```text
CONFIG_BAIZE_WIFI_SSID="<2.4 GHz Wi-Fi 名称>"
CONFIG_BAIZE_WIFI_PASSWORD="<Wi-Fi 密码>"
CONFIG_BAIZE_WS_URL="ws://<电脑局域网IPv4>:8765/ws/baize"
CONFIG_BAIZE_WS_TOKEN="<与 L2 相同的网关令牌>"
```

首次构建使用 `idf.py set-target esp32s3`，再运行 `idf.py build`。如果已生成 `sdkconfig`，修改地址或令牌时也要同步修改其中的对应项。烧录前将 J20 置于左侧两列以连通 CH340 串口，J18 保持出厂下方两行。用 VID/PID 动态匹配串口：

```powershell
$BaizeSerial = (python -c "import serial.tools.list_ports as lp; ports=[p.device for p in lp.comports() if (p.vid,p.pid)==(0x1A86,0x7523)]; assert len(ports)==1, 'Expected one CH340'; print(ports[0])").Trim()
idf.py -p $BaizeSerial -b 460800 flash
```

启动并连上 L2 后，长按 `KEY4` 约 3 秒取得六位结契码，再在 App 的设备绑定入口输入配对码及设备 ID（实板 MAC）完成绑定。短按 `KEY4` 切换桌搭／圆屏手表，短按 `KEY1` 直接开麦，短按 `KEY2` 休眠／唤醒，短按 `KEY3` 切换电脑投屏。默认唤醒词为“白泽白泽”。

要额外联调手表主动干预的 HTTP 轮询，可将 `main/watch_mode/esp32_intervention_config.local.h.example` 复制成 `esp32_intervention_config.local.h`，填写 L3 的局域网地址、实板设备 ID 和首次绑定签发的设备密钥后重新构建。基本语音和表盘演示可先用默认手表界面完成。摄像头、MAX30102 脉搏血氧模块和 FAT32 TF 卡按演示功能选装。

## 架构

[查看本次集成的架构影响](ARCHITECTURE_IMPACT.md)。
