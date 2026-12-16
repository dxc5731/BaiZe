# 算法协作启动包（给 A / B 两位）

> 本目录是"未实现算法"双人分工的**开工启动包**。看完 README + 两份设计文档 + 共享模型，即可并行开发。
> 日期：2026-12-14

---

## 1. 这是什么

把"还没实现的算法"拆成两个**低耦合**的包，靠一份**冻结契约**拼起来：

- **A：理解与证据内核** → 把多源证据融合成"状态快照"
- **B：感知与交互决策** → 产出"证据条目" + 决定"要不要/怎么干预"

两人**只通过 `Evidence` 和 `StateSnapshot` 两个数据结构交互**，禁止 import 对方内部实现。

---

## 2. 先读这三样（按顺序）

| 顺序 | 文档 | 作用 |
|---|---|---|
| 1 | `设计/数据链路与算法梳理.md` | 全景：模型→维度→字段→算法；**§9.5 是分工**，§6.3-B 是待写算法清单 |
| 2 | `设计/接口契约-冻结版.md` | **冻结契约**：Evidence / StateSnapshot 字段、函数签名、兜底规则 |
| 3 | `算法协作/shared/models.py` | 上面的**代码版**（Pydantic），两人都 import 它 —— 字段名以此为准 |

> 契约文档是"提议冻结稿"：**两人确认签字后即冻结**，之后改字段走版本号 + 双方同意。

---

## 3. 目录结构

```
算法协作/
├── README.md                  # 本文件
├── shared/
│   └── models.py              # 共享模型（Evidence / StateSnapshot），单一真相源
├── mock/
│   ├── evidence_sample.json   # 证据条目样例（A 拿来做融合输入的 mock）
│   └── snapshot_sample.json   # 状态快照样例（B 拿来做决策输入的 mock）
└── samples/                   # 真实样本（格式已定，见 samples/samples_README.md）
    ├── samples_README.md      # 样本规范（字段/用法/隐私红线）
    ├── to_evidence.py         # 手表+对话样本 → Evidence 列表（一键）
    ├── photos/                # B 用：照片 + manifest.json（含金标准姿态）
    ├── watch/                 # A 用：生理时序 CSV
    └── dialogue/              # A 用：对话 JSONL（含金标准情绪/意图）
```

---

## 4. 分工一览

### A · 理解与证据内核
| 项 | 内容 |
|---|---|
| #1 | 6 维估计与融合公式（原九维重构为 6 维） |
| #8 | 各维阈值 / 融合权重标定（与 #1 强耦合） |
| #2 | 证据可信度打分公式 |
| #3 | 多源冲突判定 + 只发问不裁决 |
| 产出 | `StateSnapshot`（只由 A 写） |
| 依赖 | 只读 `Evidence` |

### B · 感知与交互决策
| 项 | 内容 |
|---|---|
| #4 | 观看姿态推断（视觉模型选型 + 校准） |
| #5 | 意象共鸣匹配 |
| #6 | 时机闸门打分 / 阈值 |
| #7 | 红旗多模态（语音/体征融合；文本已实现） |
| 产出 | `Evidence`（姿态/风险等）+ 交互时机 |
| 依赖 | 只读 `StateSnapshot` |

### 共同
- **#9 评测方案**：两人共同定协议（指标/数据/阈值），各自实现本模块指标。

---

## 5. 怎么开工（步骤）

1. **读**：上面 §2 的三样。
2. **确认契约**：在 `设计/接口契约-冻结版.md` §7 确认区签字（或群内回复"确认"）。
3. **拉骨架**：两人都 `from shared.models import Evidence, StateSnapshot`，以此为唯一数据结构。
4. **各自用 mock 跑通**：
   - A：用 `mock/evidence_sample.json` 喂 `fuse_to_snapshot`；
   - B：用 `mock/snapshot_sample.json` 喂 `should_intervene`。
5. **真实契约联调**：结构不变，只换真实调用。
6. **demo 链路**：串成一条"证据→快照→干预"的可演示流程（见 §7 联调归属）。

---

## 6. 防"合不上"的五条硬规则

1. 只经冻结 schema / 函数签名交互，**禁止 import 对方内部实现**；
2. 契约变更须**双方同意 + 版本号 + 向后兼容**；
3. 各自目录 ownership，PR 互审；
4. **全程 mock 并行**，先各自跑通再联调；
5. 唯一共享出口 = `Evidence` + `StateSnapshot` 两个结构。

---

## 7. 还需项目负责人拍板的三件事（否则会卡）

- [ ] **代码归属**：两人各自目录、共用仓库/分支规则、谁 review 谁。
- [ ] **真实样本**：B 要**照片样本**（做观看姿态/意象共鸣）；A 要**一段手表+对话样例数据**（做融合与标定）。**格式已定**：见 `samples/samples_README.md`；`python samples/to_evidence.py` 可一键把样本转成 Evidence。
- [ ] **联调/demo 归属**：谁把"证据→快照→干预"串成 demo（建议 A 统筹主链路，B 供感知模块）。

---

## 8. 变更流程

1. 要改字段/结构 → 先改 `shared/models.py` + `设计/接口契约-冻结版.md`；
2. `SCHEMA_VERSION` 升号（1.0 → 1.1）；
3. 通知对方确认，保证向后兼容（新增字段给默认值，不改旧字段语义）；
4. 同步更新 `mock/*.json` 样例。

---

## 9. 快速自检

```bash
# 校验共享模型可用（应打印两条 JSON）
python shared/models.py
```

```python
# 用 mock 校验证据能被模型解析
import json
from shared.models import Evidence, StateSnapshot
evs = [Evidence(**e) for e in json.load(open("mock/evidence_sample.json", encoding="utf-8"))]
snap = StateSnapshot(**json.load(open("mock/snapshot_sample.json", encoding="utf-8")))
print(len(evs), "evidence ok;", snap.snapshot_id, "snapshot ok")
```
