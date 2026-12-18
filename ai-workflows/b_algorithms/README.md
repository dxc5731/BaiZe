# b_algorithms —— B 侧待办算法（#4 #5 #6 #7）

> 对应《数据链路与算法梳理》§6.3-B 的 B 分工；数据结构沿用《接口契约-冻结版》：
> `Evidence` / `StateSnapshot`（`models.py` 为代码版，单一真相源）。
> 接在 `feat/a-side-v1` 上，**纯新增、纯函数、无 DB/网络依赖**（#7 文本红旗复用后端 `safety.assess_safety`，不可用时降级为关键词）。

## 模块 ↔ 待办项

| 待办 | 模块 | 入口 | 产出 |
|---|---|---|---|
| #4 观看姿态推断 | `gaze_posture.py` | `infer_gaze_posture(image_ref)` | `Evidence(d1, gaze_posture)` |
| #5 意象共鸣匹配 | `imagery_resonance.py` | `match_imagery(snapshot, photo_library)` | `List[Evidence(d1, imagery_match)]` |
| #6 主动干预模式策略 | `timing_gate.py` | `decide_intervention(mode, type, context)` | `{allowed, channel, reason}` |
| #7 红旗多模态 | `red_flag_fusion.py` | `detect_red_flag(evidence_list)` | `Evidence(safety, red_flag)` 或 `None` |

## 与既有实现的衔接

- **#4**：基线是图像启发式特征（亮度/对比/饱和/边缘密度/留白/色温/对称）→ 姿态标签
  `quiet|focused|open|hurried|farewell`；`classify_posture_features()` 可整体替换为 VLM 调用，
  契约不变。校准：`evaluate_posture_accuracy(manifest.json)`（金标准 `expected_posture`）。
- **#5**：状态 ↔ 照片姿态都映射到「效价-唤醒」二维，高斯相似度 + 阈值 + top_k。
  照片库来自 manifest（`load_photo_library`），真实运行时姿态可用 #4 推断结果覆盖。
- **#6**：**主动干预模式策略（产品护栏，不是打分算法）**。用户设置三档：
  `silent` 勿扰 / `gentle` 中档（默认，卡片+轻震、不语音、含情绪）/ `open` 完全放开（可语音，高敏感仍不语音）。
  `critical` 安全红旗穿透一切抑制，走最私密通道（静默+推手机）。夜间免打扰/冷却/24h 频次是放行后的二道软门。
  `score_state_need` 降级为可选强度参考（不参与准入）。
- **#7**：文本红旗复用 `app.workflows.safety.assess_safety`（怕死/否认防误杀保留）；
  新增语音声学线索（`instability/tremor/distress/panic/arousal`）与体征（`hr>=150`、`spo2<=90`、`emergency`；
  心率持续：≥2 次 `hr>=120` 判持续高，单次中等心率不误报）融合。
  仅作风险信号，不构成诊断。

## 测试

```powershell
python -m unittest discover -s ai-workflows/tests -p "test_b_algorithms.py" -v
```

## 约定备忘

- `StateSnapshot` 数值约定（本包假定，需与 A 确认）：
  `d1.value ∈ [-1,1]`（效价，`d1.label` 提供唤醒线索）；`d2.value ∈ [0,1]`（压力负荷）；
  `d4.value ∈ [0,1]`（精力，越大越充足）。
- 改字段 = 改契约：须双方同意 + 升 `SCHEMA_VERSION`。

## 待接入（TODO，做用户设置/配置字段前先看这里）

- **#6 用户设置字段 `intervention_mode`（勿漏）**：
  - 账号级用户设置；值 `silent`（勿扰）/ `gentle`（中档，默认）/ `open`（完全放开）。
  - 设置页三档 UI + 文案；后端配置存储；纳入 `device.config_sync` 下发到桌搭/手表。
  - **所有主动干预前**调用 `decide_intervention(mode, intervention_type, sensitive=..., context=..., snapshot=...)`：
    - 手表/桌搭/App 主动卡片、提醒、语音；不影响用户主动发起的对话回复。
    - 高敏感内容在 `open` 也不语音（`card_vibrate`）；`critical` 穿透走 `private_push`。
    - 二道软门（在场/冷却/免打扰/24h 频次）在放行后生效。
  - 验收：改设置即刻影响 `decide_intervention` 结果；默认 `gentle`；测试见 `tests/test_b_algorithms.py::TimingGateTests`。
- **#7 红旗接入**：`detect_red_flag()` 的消费方（A 侧 workflow 熔断/critical 拦截 + 热线话术）尚未接线；
  持续心率判定需要设备上报多次 physio `Evidence`（≥2 次 hr≥120）。
- **#4/#5 照片能力**：v0.3 设计在 `软创/设计/照片理解与意象-算法设计.md`，等老师讨论后再定，勿直接开写。
