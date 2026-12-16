# b_algorithms —— B 侧待办算法（#4 #5 #6 #7）

> 对应《数据链路与算法梳理》§6.3-B 的 B 分工；数据结构沿用《接口契约-冻结版》：
> `Evidence` / `StateSnapshot`（`models.py` 为代码版，单一真相源）。
> 接在 `feat/a-side-v1` 上，**纯新增、纯函数、无 DB/网络依赖**（#7 文本红旗复用后端 `safety.assess_safety`，不可用时降级为关键词）。

## 模块 ↔ 待办项

| 待办 | 模块 | 入口 | 产出 |
|---|---|---|---|
| #4 观看姿态推断 | `gaze_posture.py` | `infer_gaze_posture(image_ref)` | `Evidence(d1, gaze_posture)` |
| #5 意象共鸣匹配 | `imagery_resonance.py` | `match_imagery(snapshot, photo_library)` | `List[Evidence(d1, imagery_match)]` |
| #6 时机闸门打分 | `timing_gate.py` | `should_intervene(snapshot, context)` | `{open, level, score, reason}` |
| #7 红旗多模态 | `red_flag_fusion.py` | `detect_red_flag(evidence_list)` | `Evidence(safety, red_flag)` 或 `None` |

## 与既有实现的衔接

- **#4**：基线是图像启发式特征（亮度/对比/饱和/边缘密度/留白/色温/对称）→ 姿态标签
  `quiet|focused|open|hurried|farewell`；`classify_posture_features()` 可整体替换为 VLM 调用，
  契约不变。校准：`evaluate_posture_accuracy(manifest.json)`（金标准 `expected_posture`）。
- **#5**：状态 ↔ 照片姿态都映射到「效价-唤醒」二维，高斯相似度 + 阈值 + top_k。
  照片库来自 manifest（`load_photo_library`），真实运行时姿态可用 #4 推断结果覆盖。
- **#6**：通用闸门（与 `care_plan_workflow` 的限频/免打扰互补）。硬门：不在场/冷却/免打扰/24h 过频；
  `risk_level=critical` 无条件开口；`warning` 可绕过免打扰。阈值 `DEFAULT_THRESHOLDS` 为数据标定项。
- **#7**：文本红旗复用 `app.workflows.safety.assess_safety`（怕死/否认防误杀保留）；
  新增语音声学线索（`instability/tremor/distress/panic/arousal`）与体征（`hr>=150`、`spo2<=90`、`emergency`）融合。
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
