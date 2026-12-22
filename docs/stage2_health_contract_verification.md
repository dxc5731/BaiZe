# 白泽体征双链路 Stage 2 交付与测试报告

验证对象为 feat/android-client-v1 分支、06badcc 基点上的当前工作树，包含已验收的 Stage 1 改动。

## 验证结果

| 项目 | 实测结果 |
|---|---|
| Python 联合套件 | 205 通过，0 失败。原有 110 项、Stage 1 的 13 项、本轮新增 82 项全部执行。224 条警告来自测试环境的 Starlette TestClient 弃用提示及 JWT 测试密钥长度提示。 |
| 六项体征的全部有无组合 | 64/64。每个组合独立注册账号、绑定设备、经 HTTP 上传，核对隔离 SQLite、事实集合、原值、单位、来源、评估与事件轮询。全新账号中任意非空子集只有事实，体征齐全的一行同样不能代替成熟基线和连续窗口。 |
| 新增专项测试 | 18/18。覆盖目标切换、逐项隔离、恢复窗口、零尺度、撤权、访客与演示隔离、可信读数冲突、红旗自述、WF1 和 WF6。 |
| Android | 20/20 JVM 测试通过（7 + 13），assembleDebug 成功。BaiZe_Pixel7_API34 上 adb install -r 成功；MainActivity 冷启动 Status 为 ok，总耗时 4482 ms。1080×2400 截图为 1,007,175 字节，RGB 三通道标准差约为 28.8、17.9、17.2。 |
| 数据迁移 | 全新 SQLite 升至 b7420ac832fe。另从旧库只读备份制作独立副本，升级到 a31b02e118f1 后加入测试撤权记录，再升至新版本，核验旧授权栅栏存在、integrity_check 为 ok。未改动工作区业务数据库。 |
| 静态检查 | 选定的 18 个后端、内核、测试及迁移 Python 文件通过 Ruff；已跟踪文件 git diff --check 通过。 |

## 前后端契约

原有 POST /api/v1/wearables/snapshot 与 /api/v1/wearables/stream-window 路径保留。手机平铺快照、批量样本、设备 WS 的 sensor.vitals_window 使用同一逐项入口。watch.ack.payload 对应 HTTP 的 data。GET /api/v1/wearables/assessment 支持按 target、device_id、consent_scope、is_demo 读取并按当前时刻重新检查有效期。

| 对象 | 调用方应读取的内容 |
|---|---|
| facts、evidence_ids | 合格观测逐项带值、单位、测量时间、接收时间、设备、来源事件 ID、修订号和 origin。基线可追溯到历史观测。 |
| assessment、degradation_level | 当前目标的可复算统计。Level 3、Level 4 及未决冲突均返回 null。 |
| safety_action | 新鲜、可信的高危单项可触发复测，低质量极值提示重新采集。当用户明确表达红旗症状时，即使体征为空也可返回 emergency_help。 |
| quality_flags、missing_reasons、imputed_flags | 分别记录未通过质控的观测及原因、缺项原因、上游声明的预测来源。上游未报告 SQI 时标 quality_unknown，活动未知时不作静息推断。 |
| confidence_pct、confidence_status、conflict_status、reason_codes | 当前没有目标概率校准包。描述统计标 uncalibrated，缺乏评估标 unavailable，百分比均为空。同一时刻同项可信读数跨越安全分类边界时标 unresolved。 |
| measured_at、received_at、as_of、valid_until、policy_version、is_demo | 最新事实的测量时间、服务器收到请求时间、评估时刻、下一次复核截止时间、策略版本及数据域。 |

旧调用方仍可读取已生成实时决策的 event_id、should_popup、gate 等兼容字段。空请求或仅慢变量输入未必有 gate。演示轮询和 WS 订阅显式选择 is_demo=true；专用配对演示设备自动识别。授权撤回后同域旧缓存重传只返回空状态。

Android 的 WearableHealthSnapshotDto 生理字段默认 null。DemoSnapshotFactory.createSandboxDemo() 显式生成带演示标记的样本。旧缓存无法证明账号与测量来源时丢弃；个人档案中的体重不能自动生成手表测量、肌肉率或 BMI。结构化响应类型为 HealthResponseDto。

## 计算条件与审计覆盖

| 审计项 | 已验证的行为 |
|---|---|
| E01、E02、E03、E04、E06 | 上传七个参考日与五个连续静息分钟，依次验证穿戴单链路、缺少辅助项、完整数据和核心 HR 缺失。足量后加入体重不改变静息评估。失效后连续窗口重新积满才恢复。 |
| E05、E26 | 三夜睡眠目标按本地自然日去重，只有一晚时输出覆盖 1 天、均值为空，补足后给出三夜均值。单次体重不能给两周趋势。WF6 区分 observed_sleep_days 与 requested_days。 |
| E07、E08、E09、E10 | 正常单项、单次极值、低 SQI 极值、仅有静态画像、直接表达红旗分别验证事实、评估和动作。 |
| E11、E12、E14 | 空数组、全空或全失效、同行合法 HR 与越界血氧、负数、非有限数值字符串、未知单位、无质量、未知活动及相反质量逐项验证。低 SQI 不计入独立生理复测。 |
| E22、E24 | 无成熟历史、MAD=0、更换设备、演示与实测同刻、访客、撤权重传、单包夹带演示数据。HTTP/WS 比对事实 ID，断流后读取过期状态。 |
| Stage 1 回归 | 无测量时间的旧断言已改为验证 HTTP 200、Level 4、明确时间原因和禁止弹窗。测试极值动作的旧夹具显式声明质量与活动。继续执行晚到、未来、修订、复测、BMI 下溢和投递出口到期检查。 |

静息目标使用近 28 天内同设备、同节律时段、同工作日/周末类别的静息数据。每日先取中位数，每天一票；至少 7 个合格日后计算参考中位数和 MAD。当前窗口取连续 5 个静息分钟的分钟中位数，再算 (HR − median)/(1.4826 × MAD)。尺度为零或无可用参考时暂停标准化。演示剧本使用显式模拟的前置个人历史，与 14 天回放分开。

Level 0 表示静息窗口、同窗 HRV、血氧、计步及睡眠背景齐备；Level 1 表示有睡眠背景而部分辅助项缺失；Level 2 输出能独立成立的单链路统计。Level 3 仅有有限事实或画像，Level 4 没有可靠观测。sleep_3d 需覆盖三个本地日，weight_14d 需覆盖十四个本地日。兼容 body_trend 可另外描述窗口内至少三个实测日期之间的变化。

当前实现输出描述统计，未将其验证为疾病风险或情绪判别概率。上游预测有标记且不参与评估或告警。未验证范围包括跨设备连续趋势残差仲裁、真机穿戴信号质量、生产 PostgreSQL 迁移和临床有效性。Android 验证覆盖 JVM 契约与模拟器启动，未执行真实手表的持续采样。

## 复现与变更位置

在 backend 目录执行以下命令。

    ../app-android/.venv/Scripts/python.exe -X utf8 -m pytest --import-mode=importlib -vv -s -o asyncio_default_fixture_loop_scope=function tests ../ai-workflows/algorithm-collab/tests ../ai-workflows/algorithm-collab/kernel_a/tests/test_kernel_a.py ../ai-workflows/tests --tb=short

Android 验证使用 JDK 17、:app:assembleDebug、:app:testDebugUnitTest 及 --offline --console=plain 参数。中文路径下 JVM 测试类装载失败，本机通过临时 ASCII 盘符映射同一 checkout 后通过。最终 APK 为 app-android/app/build/outputs/apk/debug/app-debug.apk，SHA-256 为 be2cced7825d55f7d049b227589514ad7774d7dabaa4335203a60511d2742538。

| 范围 | 文件 |
|---|---|
| HTTP、WS、域隔离和报告查询 | backend/app/api/v1/{wearables,device_ws,reports}.py，backend/app/services/{device_gateway,app_gateway}.py |
| 质控、策略和存储 | backend/app/services/health/{contract_v2,policy_v2,schemas,ingestion,store,events,demo,context}.py，backend/app/models/health.py，backend/alembic/versions/b7420ac832fe_health_contract_v2.py |
| 内核 | ai-workflows/algorithm-collab/health_kernel/{quality,baseline,segmentation,anomaly_gate,sleep_metrics,body_trend,evidence_builder}.py，health_kernel/scenarios/linche_14d.py，shared/health_models.py，intervention_kernel/{pipeline,context_router,moments}.py |
| 工作流 | backend/app/workflows/{conversation_workflow,extended_contracts,health_voice,report_workflow}.py |
| Android 与演示 | ApiModels.kt、ConversationApi.kt、ConversationRepository.kt、LocalDatabase.kt、TokenManager.kt、BaizeSystemCapabilities.kt、LingjingDeviceHubScreen.kt、ProfileScreen.kt、WellnessAndAcupointCatalog.kt，backend/app/watch_stage/stage.js，scripts/health_simulator/mock_esp32_watch.py |
| 契约与测试 | design/接口与数据/接口契约-冻结版.md，backend/tests/test_dual_link_e2e.py，ai-workflows/algorithm-collab/tests/{test_health,test_interventions}.py，Android 的 BaizeCoreUnitTest.kt、FullFeatureAndContractVerificationTest.kt |
