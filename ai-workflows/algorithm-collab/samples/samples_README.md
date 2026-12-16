# 样本数据规范（samples）

> 给 A（融合/标定）和 B（视觉/意象/评测）"不等真实采集就能开工"的开发样本。
> 日期：2026-12-14

## 隐私红线（务必遵守）
- 样本一律用**虚构 / 脱敏 / 已授权**数据；照片去掉可识别身份的人脸与环境敏感信息。
- 手表样本遵循"生理原始数据不出端"原则：**仅本地开发用，不要上传公网/公共仓库**。

## 目录
```
samples/
├── samples_README.md            # 本文件
├── to_evidence.py               # 把手表/对话样本转成 Evidence 列表（供 A 直接用）
├── photos/                      # B 用：观看姿态 / 意象共鸣
│   ├── manifest.json            # 每张照片的元信息 + 金标准姿态
│   └── （放 .jpg 图片，自行添加）
├── watch/                       # A 用：生理时序
│   └── watch_timeseries_sample.csv
└── dialogue/                    # A 用：对话样例（融合 + 评测金标准）
    └── dialogue_sample.jsonl
```

## 1. photos/（给 B）
- **放图**：把若干张 jpg/png 放进 `photos/`（如 `leaf.jpg`、`desk.jpg`）。
- **manifest.json**：每张图的元信息与金标准（B 推断结果与此对比做评测）：
  | 字段 | 说明 |
  |---|---|
  | `photo_id` | 唯一ID |
  | `file` | 相对路径（如 `photos/leaf.jpg`） |
  | `taken_at` | 拍摄/选用时间（ISO） |
  | `note` | 备注（场景/构图） |
  | `expected_posture` | 金标准姿态枚举（如 `quiet`/`focused`/`open`），可空 |
- **姿态枚举**：先用 `quiet / focused / open / hurried / farewell`，B 若要改，manifest 与本枚举同步改。

## 2. watch/（给 A）
`watch_timeseries_sample.csv` 列定义：
| 列 | 单位 | 维度 | 说明 |
|---|---|---|---|
| `ts` | ISO | — | 时间点（东八区） |
| `heart_rate` | bpm | d2 | 实时心率 |
| `rmssd` | ms | d2 | HRV（可空） |
| `stress` | 0–100 | d2 | SDK 压力值 |
| `sleep_min` | min | d3 | 前一晚睡眠时长 |
| `sleep_efficiency` | % | d3 | 睡眠效率 |
| `deep_min` | min | d3 | 深睡 |
| `rem_min` | min | d3 | REM |
| `steps` | 步 | d4 | 累计步数 |
| `sedentary_min` | min | d4 | 久坐时长 |
- 空值留空即可（不要写 0 冒充）。

## 3. dialogue/（给 A）
`dialogue_sample.jsonl`：每行一条对话（JSONL，一行一个 JSON）：
| 字段 | 说明 |
|---|---|
| `dialogue_id` | 唯一ID |
| `ts` | 时间（ISO） |
| `user_text` | 用户原话 |
| `gold_emotion` | 金标准情绪 `{valence, arousal, label}`（可空） |
| `gold_intent` | 金标准意图 `listen/advice/rest/connect/growth`（可空） |

## 4. 一键转 Evidence（给 A）
```bash
python samples/to_evidence.py
```
- 读 `watch/` + `dialogue/` → 生成 `Evidence` 列表 → 打印数量，并写 `samples/_generated_evidence.json`。
- 映射：watch 生理 → d2（心率/HRV/压力）、d3（睡眠）、d4（活动）；dialogue → d1（情绪）+ d5（意图）。
- A 可直接把该列表喂给 `fuse_to_snapshot` 做融合/标定。

## 5. 扩展约定
- 加数据：按同格式**追加**行/项即可，不要改列名/字段名。
- 评测集可单独放 `gold_labels/`（可选），格式同上。
- 任何字段语义变更 → 同步改本文件 + `shared/models.py` + 契约版本号。
