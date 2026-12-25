# 白泽三项创新点基础测评

本轮使用公开数据回放。三组实验分别对比照片识别、对话证据召回和体征目标融合。表中为实测值，完整指标和 CIFAR-10 抽样索引见 [results.json](results.json)。

| 模块 | 公开数据与样本量 | 实测结果 |
|---|---|---|
| 照片理解 | CIFAR-10 测试集，10 类各 30 张 | 多模板 CLIP Top-1 **86.7%**，Top-3 **96.7%**。门控覆盖 **67.7%**，已输出结果的正确率 **96.6%** |
| 长期记忆 | LoCoMo，10 组对话，1,531 道有证据的可回答问题 | Recall@3，字符二元组 **23.1%**，纯向量 **38.6%**，向量加图 **32.4%**，向量加图与门控 **32.4%** |
| 体征双链路 | BIDMC，53 条记录，独立测试集 140 个一分钟窗口 | 双链路输出 128 个窗口，覆盖 **91.4%**。在同一批窗口上，融合、当前脉搏与历史 ECG 单路的 MAE 分别为 **0.62、0.60、1.05 bpm** |

## 照片理解

![CIFAR-10 照片分类结果](photo.png)

使用本地量化 CLIP 图像和文本编码器，对 10 个类别计算相似度。固定随机种子 2026，每类抽取 30 张。对比随机猜测、单模板和三模板，另外按最高相似度 ≥ 0.21 且前两名分差 ≥ 0.015 判定是否输出标签。三模板 Top-1 为 260/300，单模板为 264/300。门控对 203 张图输出标签，其中 196 张正确。三模板在本次样本上的 Top-1 略低于单模板。汽车是多模板方法识别最弱的一类，20/30。

CIFAR-10 图像为 32 × 32。实验直接调用生产编码和相似度函数，越过手札照片的质量过滤，并将类别限定为数据集的 10 类。结论适用于封闭类别识别，手札开放场景、图文对齐、重访和选片满意度需要单独的用户或人工标注评测。[CIFAR-10](https://www.cs.toronto.edu/~kriz/cifar.html) · [CLIP 权重](https://huggingface.co/Xenova/clip-vit-base-patch32)

## 长期记忆

![LoCoMo 记忆证据 Recall@3](memory.png)

LoCoMo 的每条历史发言作为索引节点，原始证据 ID 用作评测金标。由于数据为英文，向量检索使用 BGE-small-en-v1.5。图边由跨会话、同一说话人的高相似发言自动连成，同一节点最多两条边，建图过程不读取题目和金标。评测调用项目的时间线召回函数。各方法最多提交 3 个证据 ID，图方法按各时间线的种子和近期节点顺序填入预算。Recall@3 先计算每题找回的证据比例，再对题目平均。

- 409 道多证据问题中，纯向量、图扩展和图扩展加门控的 Recall@3 分别为 **20.0%、17.6%、17.4%**。结果显示在固定三条证据预算下，扩展节点会挤占直接命中。
- 446 道数据集对抗题中，0.54 门槛只拒召 1 道。对抗题往往引用了真实的相关上下文，因此“检索到任一候选”的比例 **99.8%** 衡量的是门控行为，生成回答的正确性需要单独评测。这一结果也不足以证明中文门槛能直接用于英文。
- 实验隔离评估检索与图展开。生产的逐字证据抽取、因果关系判定和生成回复质量没有用 LoCoMo 测量。公开数据实验中的相似度图是代理，勿据此推断真实因果图一定提高或降低召回。[LoCoMo](https://github.com/snap-research/locomo) · [THEANINE](https://aclanthology.org/2025.naacl-long.435/) · [BGE 英文权重](https://huggingface.co/Xenova/bge-small-en-v1.5)

## 体征双链路

![BIDMC 心率回放误差](physio.png)

BIDMC Numerics 提供同步的 ECG 心率和光电容积脉搏。取一分钟中位数，要求相关信号每窗至少 45 次有效读数。用当窗脉搏模拟当前观测，用前一分钟 ECG 心率模拟历史引用，当窗 ECG 心率为参照。按记录编号拆分训练、验证、测试集，分别为 22、11、20 条记录，不把同一记录拆到不同集合。只在训练集计算残差偏差与协方差，在验证集统计 ±3 bpm 内的命中率，测试调用仓库的目标融合与冲突门。

接受的窗口中，融合 **98.4%** 落在 ±3 bpm 内，当前脉搏单路为 **99.2%**，历史 ECG 单路为 **93.0%**。测试有 12/140 个窗口触发冲突暂缓。这轮回放提供了误差和覆盖的基线。医院数据中的信号在回放时映射到项目的两路输入，实机穿戴、手机长链路、睡眠和静息负荷的有效性仍需独立验证。回放用标定参数不进入产品配置。[PhysioNet BIDMC](https://physionet.org/content/bidmc/1.0.0/)

## 复现与操作

在仓库根目录运行。

```powershell
python -m pip install -r backend/requirements.txt matplotlib pyarrow pytest-asyncio
python -X utf8 ai-workflows/scripts/eval_innovations.py
$env:PYTHONPATH = "backend"
$env:DATABASE_URL = "sqlite+aiosqlite:///:memory:"
python -m pytest --import-mode=importlib -q backend/tests ai-workflows/tests ai-workflows/algorithm-collab/tests ai-workflows/algorithm-collab/kernel_a/tests
```

评测脚本首次运行会下载公开数据和模型到 `.cache/innovation`，后续复用缓存。图表输出到本目录。服务部署按既有方式在 `backend/` 下执行 `python -m alembic upgrade head`。Docker 使用挂载到容器内的模型目录时，可配置 `BAIZE_PHOTO_MODEL_DIR` 和 `BAIZE_EMBED_MODEL_DIR`。

- **照片**　已同步的手札编辑页点击“理解手札照片”。后端也可从 `POST /api/v1/photos/diaries/{diary_id}` 请求分析和代表帧，通过 `GET /api/v1/photos/search?q=…` 搜索，从 `DELETE /api/v1/photos/uploads/{upload_id}` 删除派生记录。模型运行在项目后端本机，处理同步到该服务的附件。设置 `BAIZE_PHOTO_MODEL_DIR` 指向评测下载的 `.cache/innovation/clip`，或把这三个模型文件放入 `backend/photo_models/clip`。当前实现支持固定标签、低质量与不确定状态、图文引用、近重复代表帧和检索。自动意象浮现、双图重访核验及 OCR 属于设计的后续层。
- **长期记忆**　设置页的长期记忆可查看已形成的多节点时间线和原句。中文向量模型可用 `python ai-workflows/scripts/download_embed_model.py` 下载。生成式建图沿用项目的 LLM 配置。关闭会话时可以回收带逐字证据的 WF2 候选。访客、待确认说话人、演示和红旗回合不进入主人记忆图。
- **体征**　复用团队分支 `1776e9c` 的质控、基线、冲突及降级逻辑。可通过 `POST /api/v1/wearables/stream-window` 或设备 WebSocket 上报合格观测，再调用 `GET /api/v1/wearables/assessment`。客户端和设备接入验证以仓库既有协议回归、离线回放为主。[体征契约](../白泽体征双链路全链路质控与降级重构验收总结.md)

