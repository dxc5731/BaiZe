# BaiZe AI Workflows（B 侧认知与陪伴引擎）

本目录与 `backend/app/workflows/` 共同构成 **B 侧独占模块**（100% 无状态、零数据库依赖），覆盖全部 6 大工作流（WF1 ~ WF6）、SunnyMind Empathy v15 中文内核、Specialized-Health 报告安全质控与静态知识种子包。

---

## 1. 目录结构

```text
backend/app/workflows/
├── contracts.py              # 已冻结 contract-v1（WF1 / WF2 / WF3 契约，只增不改）
├── extended_contracts.py     # P1 扩展契约（WF4 / WF5 / WF6）
├── llm_client.py             # 主备异步 LLMClient（通义千问主 / DeepSeek 备 + 视觉路由）
├── safety.py                 # M09 红旗高危硬拦截器（融合 Empathy v10 怕死/否认防误杀）
├── protocol_parser.py        # WF1 三段式流式增量拆包器（[META] -> 正文流 -> [[CMD]]）
├── empathy_kernel.py         # Empathy v15 中文内核（证据目录/九维/情境/K000~K005/fixed_5）
├── knowledge_loader.py       # 二十四节气、28星宿六色小注、初见问卷计分、动作卡反馈匹配
├── report_sanitizer.py       # 报告医学越界表述清洗、工程词清除、句子去重与质控校验
├── conversation_workflow.py  # WF1：实时多模态陪伴与双核调理（流式）
├── star_archive_workflow.py  # WF2：四象·二十八星宿凝星归档
├── profile_workflow.py       # WF3：白泽识人卷动态身心画像迭代
├── care_plan_workflow.py     # WF4：惊喜式自主智能关怀（限频 + 硬避免打扰）
├── fortune_workflow.py       # WF5：每日白泽灵签（含 16 支离线兜底签库）
└── report_workflow.py        # WF6：双风格身心健康报告（严谨医学参考版 + 国风典藏版）

ai-workflows/
├── contracts/examples.json   # contract-v1 校验通过的全场景示例 JSON
├── prompts/                  # 10 份中文 Prompt 模板（九维/情境/记忆/WF1~WF6）
├── seeds/
│   ├── actions/              # 12 张标准 6 字段中医动作卡（A 侧启动自动扫描导入）
│   └── knowledge/            # 规则库/星宿六色/初见问卷/天平预览/五音元数据/离线签库
├── scripts/
│   └── cli_eval.py           # 独立 CLI 交互演示 + 离线/真模型一致性评测脚本
└── tests/                    # 全量零 DB 依赖单元测试套件
```

---

## 2. 环境变量配置

未配置任何 API Key 时，全部 6 大工作流自动运行在**离线内核模式**（保障本地测试与 A/C 联调零阻断）；配置任一 Key 后自动启用真实大模型：

| 环境变量 | 说明 | 默认值 |
| --- | --- | --- |
| `DASHSCOPE_API_KEY`（或 `BAIZE_LLM_PRIMARY_API_KEY`） | 通义千问主模型 API Key | 空 |
| `BAIZE_LLM_PRIMARY_BASE_URL` | 主模型兼容接口地址 | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `BAIZE_LLM_PRIMARY_MODEL` | 主文本模型 ID（已禁用 Thinking） | `qwen-plus` |
| `DEEPSEEK_API_KEY`（或 `BAIZE_LLM_BACKUP_API_KEY`） | DeepSeek 备用模型 API Key | 空 |
| `BAIZE_LLM_BACKUP_BASE_URL` | 备用模型接口地址 | `https://api.deepseek.com/v1` |
| `BAIZE_LLM_BACKUP_MODEL` | 备用模型 ID | `deepseek-chat` |
| `BAIZE_LLM_VISION_MODEL` | 多模态视觉模型 ID（附图时自动路由） | `qwen-vl-plus` |
| `BAIZE_LLM_VISION_API_KEY` / `BAIZE_LLM_VISION_BASE_URL` | 可选独立视觉模型密钥与地址 | 复用主模型 |
| `BAIZE_WF1_INLINE_ANALYSIS` | 是否在 WF1 首字前内联跑 LLM 九维/情境（`false` 首字更快） | `false` |

---

## 3. 常用验证与评测命令

```powershell
# 1. 运行全量单元测试（零数据库、零网络依赖）
python -m unittest discover -s ai-workflows/tests -v

# 2. 运行离线一致性评测（验证红旗防误杀、K000~K005、WF1~WF6 离线基线）
python ai-workflows/scripts/cli_eval.py --mode offline

# 3. 运行真实大模型全链路实测（使用环境变量中的主/备 API Key）
python ai-workflows/scripts/cli_eval.py --mode live
```
