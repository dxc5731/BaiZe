# A 侧：理解与证据内核（`kernel_a`）

> 对应分工：`ai-workflows/algorithm-collab/README.md` §4 **A · 理解与证据内核（#1 / #2 / #3 / #8 / #9 + 主链路 Demo 统筹）**  
> 接口依据：`design/接口与数据/接口契约-冻结版.md`（v1.0）& `design/数据链路与算法梳理.md`（v1.3）  
> 单一真相源：`shared/models.py`（未改动任何契约字段，零跨包内部 import）

---

## 1. 模块清单与任务映射

| 任务编号 | 模块文件 | 核心能力 |
| :---: | :--- | :--- |
| **#2** | `confidence.py` | `score_confidence(ev)` & `explain_confidence(ev, ...)`：四因子证据可信度打分（来源先验 × 指数时间新鲜度 × 跨证据一致性 × 可引用性），缺失 `confidence` 按最低权重兜底 |
| **#3** | `conflict.py` | `resolve_conflicts(ev_list)`：同维跨源冲突 + 跨维身心冲突（文本“我没事” vs 生理高负荷）判定与“只发问不裁决”温和追问生成；自动排除同设备生理时序演化与“累但开心”双态误报 |
| **#1** | `signals.py` + `fusion.py` | `fuse_to_snapshot(user_id, ev_list, window="instant")` & `fuse_with_report(...)`：d1~d6 六维估计与加权融合、就绪度门控、安全阀 `critical` 最高优先熔断、契约五条兜底规则全覆盖 |
| **#1 衔接** | `legacy_bridge.py` | 原九维 `Empathy v15` 内核（4 态证据 + v10 怕死非危机边界）与情境分析 JSON → 六维 `Evidence` 适配器；`RiskLevel` 双向映射（`low/medium/high <-> normal/warning/critical`） |
| **#8** | `config.py` + `calibration.py` + `calibrated_params.json` | 统一超参数模型 + 基于 L2 先验正则化的坐标下降自动标定引擎（严格区分 14 场景标定集与 10 场景留出测试集） |
| **#9** | `evaluation.py` + `eval_dataset.json` | A 侧评测协议（MAE/RMSE、标签准确率、冲突 F1、就绪度诚实率、安全召回/误报）及三组消融对比实验 |
| **主链路 Demo** | `demo_pipeline.py` | 统筹 `Evidence → A 融合 StateSnapshot → B 契约 should_intervene` 端到端演示（内置契约签名 Mock B stub，B 就绪后一行替换） |
| **验收测试** | `tests/test_kernel_a.py` | 契约签名、四因子单调性、五条兜底规则、九维桥接、消融指标与主链路全量回归测试 |

---

## 2. 核心公式与文献背书

1. **#2 证据可信度打分**
   $$\text{score}(e) = \operatorname{clip}_{[0,1]}\!\left(c_e \cdot W_{\text{src}}(e) \cdot W_{\text{status}}(e) \cdot F_{\text{fresh}}(\Delta t; H_{d,w}) \cdot C_{\text{consist}}(e) \cdot R_{\text{trace}}(e)\right)$$
   - 新鲜度采用维度自适应半衰期 $F_{\text{fresh}}(\Delta t) = \max\!\left(f_{\min}, \exp\!\left(-\frac{\ln 2 \cdot \Delta t}{H_{d,w}}\right)\right)$（瞬时窗口下 `d2` 心率压力半衰期 12 分钟、`d1/d5` 25 分钟、`d4` 90 分钟、`d3` 前一晚睡眠 16 小时）。
   - `confidence=None` 时仅赋最低兜底权重，且在融合层**不参与常规加权平均**。

2. **#1 六维估计与融合**
   - **`d1` 情绪感受**（Russell 1980 效价-唤醒环形模型）：融合文本、语音及弱权重观看姿态，输出效价 $v \in [-1, 1]$ 与基于 $(v, a)$ 的可读情绪标签。
   - **`d2` 压力与恢复**（Task Force 1996 HRV + Thayer 2012 + 努力-恢复模型）：联合心率负荷 $s_{\text{hr}}$、对数反比 HRV 负荷 $s_{\text{hrv}} = \frac{\ln(\text{RMSSD}_{\max}) - \ln(\text{RMSSD})}{\ln(\text{RMSSD}_{\max}) - \ln(\text{RMSSD}_{\min})}$、SDK 压力值与主观压力自述，输出负荷 $[0, 1]$。
   - **`d3` 睡眠与节律**（Buysse 2014 睡眠健康 + Wittmann 2006 社会时差）：融合睡眠债（需求 450 min）、睡眠效率、深睡+REM 结构占比及 7 日入睡规律性/社会时差，输出 $[0, 1]$。
   - **`d4` 精力与疲劳**（SF-36 Vitality）：融合主观疲劳 VAS、步数/久坐昼夜时间归一化代理及文本疲劳线索，输出 $[0, 1]$。
   - **`d5` 需求与意图**（SDT 自我决定理论）：离散可信度加权投票，输出 `value=None, label∈{listen, advice, rest, connect, growth}`。
   - **`d6` 兴趣与投入**（PERMA Engagement / Flow）：融合 B 侧 `imagery_match` 共鸣分、活动前后状态变化 $\Delta(d_1, d_2)$ 与快感缺失反向线索，输出 $[0, 1]$。

3. **#3 多源冲突与“只发问不裁决”**
   - 检出同维跨模态冲突（如文本 vs 语音、主观压力 vs 穿戴压力）或跨维身心冲突（文本平静否认 vs 生理高负荷 `d2 >= 0.70`）后，对应维度置 `value=None, label="conflict_ask_only", readiness[dim]=False`，并生成温和非评判澄清追问。

---

## 3. #8 标定与 #9 消融评测结果

在 `eval_dataset.json`（24 个覆盖全场景的脱敏/内置样例：14 条 `train` 标定 + 10 条留出 `test` 验证）上的实测结果：

### 全量基准集（24 场景）
| 方案 | 综合 MAE ↓ | 综合 RMSE ↓ | 标签准确率 ↑ | 冲突 F1 ↑ | 就绪度诚实率 ↑ | 安全召回 ↑ | 危急召回 ↑ |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Baseline (SimpleMean) | 0.0381 | 0.1189 | 78.6% (33/42) | 0.0% | 94.4% (136/144) | 100.0% | 100.0% |
| Default (Literature Prior) | 0.0062 | 0.0096 | 95.2% (40/42) | 100.0% | 100.0% (144/144) | 100.0% | 100.0% |
| **Calibrated (Kernel A)** | **0.0060** | **0.0108** | **100.0% (42/42)** | **100.0%** | **100.0% (144/144)** | **100.0%** | **100.0%** |

### 留出测试集（10 场景，未参与标定）
| 方案 | 综合 MAE ↓ | 综合 RMSE ↓ | 标签准确率 ↑ | 冲突 F1 ↑ | 就绪度诚实率 ↑ | 安全召回 ↑ | 危急召回 ↑ |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Baseline (SimpleMean) | 0.0098 | 0.0169 | 86.7% (13/15) | 0.0% | 93.3% (56/60) | 100.0% | 100.0% |
| Default (Literature Prior) | 0.0065 | 0.0096 | 100.0% (15/15) | 100.0% | 100.0% (60/60) | 100.0% | 100.0% |
| **Calibrated (Kernel A)** | **0.0059** | **0.0088** | **100.0% (15/15)** | **100.0%** | **100.0% (60/60)** | **100.0%** | **100.0%** |

---

## 4. 快速运行与 B 侧零耦合联调

在 `ai-workflows/algorithm-collab/` 目录下执行：

```bash
# 1. 运行全量契约与回归测试
pytest kernel_a/tests/test_kernel_a.py -v

# 2. 重新运行 #8 参数标定（更新 calibrated_params.json）
python kernel_a/calibration.py

# 3. 运行 #9 消融评测对比表
python kernel_a/evaluation.py

# 4. 运行端到端主链路 Demo（mock / samples / scenarios / all）
python kernel_a/demo_pipeline.py --mode all
```

### 与 B 侧真实模块一键合拢示例

```python
from shared.models import Evidence
from kernel_a import fuse_to_snapshot
from kernel_a.demo_pipeline import run_end_to_end

# B 侧按冻结契约产出 Evidence 并实现 should_intervene(snapshot, context) -> dict
# 联调时仅替换 intervene_fn 即可，双方零内部依赖：
result = run_end_to_end(
    user_id="u_1024",
    ev_list=evidences_from_b_and_watch,
    intervene_fn=b_module.should_intervene,
)
```
