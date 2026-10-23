# T-303：候选激活契约修订报告

## 任务信息

- 任务：六组合稳定性测试；Q-021实施修订，不是最终60例任务验收。
- 执行者：Codex根及三位隔离实现/独立复核者。
- 时间：2026-10-24，约06:30—07:00（北京时间）；精确命令时钟见原日志。
- 状态：IN_PROGRESS；旧cohort封存保留，新完整60例尚待另行登记。

## 执行摘要

新研究输出Plan v4，明确多空候选均未激活、价格触发不签发执行许可，并将来源绑定、选择依据、全侧观望/解除条款、未知处置和实际入场重核纳入冻结审核材料。概率、几何、费用、证据数量与独审标准保持不变。PC及脱库HTML显示这些事实；v1/v2/v3序列化、实际审核输入及旧报告原字节保留。

用户最新自主决策授权见Q-022。原cohort12例及4次正常revise仍保留，不与新配置拼接；本修订没有新付费模型调用，也不计真实业务合格。

## 交付物清单

- `apps/pc_v3/src/api/activation.test.tsx`（108行）
- `apps/pc_v3/src/api/reportActivation.ts`（77行）
- `apps/pc_v3/src/api/reportActivationFixture.ts`（27行）
- `apps/pc_v3/src/api/reportActivationPolicy.ts`（79行）
- `apps/pc_v3/src/api/reportActivationTypes.ts`（22行）
- `apps/pc_v3/src/api/reportPlan.ts`（69行）
- `apps/pc_v3/src/api/reportTypes.ts`（34行）
- `apps/pc_v3/src/components/reportActivation.tsx`（21行）
- `apps/pc_v3/src/components/reportOverview.tsx`（49行）
- `packages/core_v3/forecast/plan_activation.py`（196行）
- `packages/core_v3/forecast/plan_activation_models.py`（101行）
- `packages/core_v3/forecast/plan_models.py`（334行）
- `packages/core_v3/forecast/plan_policy.py`（37行）
- `packages/core_v3/forecast/planner.py`（98行）
- `packages/core_v3/reporting/html_activation.py`（62行）
- `packages/core_v3/reporting/html_sections.py`（276行）
- `packages/core_v3/reporting/renderer.py`（56行）
- `packages/core_v3/research/stage_plan.py`（97行）
- `tests/v3/forecast/test_plan_activation.py`（93行）
- `tests/v3/forecast/test_plan_activation_compatibility.py`（43行）
- `tests/v3/forecast/test_plan_activation_validation.py`（119行）
- `tests/v3/reporting/test_renderer_activation.py`（59行）
- `tests/v3/reporting/test_renderer_watch.py`（61行）
- `tests/v3/research/test_long_72h_chain.py`（193行）
- `tests/v3/research/test_long_chain.py`（105行）
- `tests/v3/research/test_plan_activation_stage.py`（38行）
- `tests/v3/research/test_review_provenance.py`（47行）

另提交本报告、机器摘要 `T-303-activation.json` 和 Q-022；原录制、截图及较大命令日志留在摘要指定的D盘证据目录，不复制进Git。

## 验收命令执行结果

```text
.venv/Scripts/python.exe tools/v3_check.py
Total files checked: 291
0 errors, 0 warnings, 0 informations
v3 检查通过。

.venv/Scripts/python.exe -m pytest tests/v3 -q
FAILED tests/v3/reporting/test_renderer_watch.py::test_actual_watch_branch_renders_every_release_requirement
1 failed, 1370 passed in 321.65s (0:05:21)

# 上述唯一失败确认是v4精确标题更新；增加schema4断言，保留全部解除条件断言。
.venv/Scripts/python.exe -m pytest tests/v3/reporting -q
108 passed in 58.42s

PC Vitest（全部）
Test Files  10 passed (10)
Tests  110 passed (110)
Duration  837ms
tsc --noEmit: exit 0
Vite build: 782ms
```

完整套件首次结果如实保留，未改生产逻辑来迎合标题测试。只有断言更新后的报告模块108项已重跑，未声称重跑1371项全绿。

独立复核：后端、PC新增契约、HTML及该标题更新均Critical 0 / Important 0；PC另10项独立篡改测试通过。三份合成原生watch/short/long导出经当前生产PC parser+SSR全部接受，12项篡改全拒。当前根实现脱库读取旧8份真实报告JSON/HTML、12条审核输入逐字相同；额外实际v1方案/审核输入不变。

实际浏览器在隔离8052/8053服务验证三种候选、四个前置条件展开、直接刷新、真实JSON/HTML下载；下载字节等于严格快照及当前脱库渲染，禁止SQLite/socket的独立重算通过。API停止显示读取失败，重启后“重新读取”恢复。所有样本均显式合成，不计实际模型或长期合格率。

## 已知问题 / 偏离任务卡

- Q-021主动封存旧未完整cohort，修订后另行事前登记完整60个新UUID；不把8份发布冒充完成60，也不把4次revise改成功。
- 运行阶段固定v4，旧主链测试中4处版本期望及1处标题期望随契约更新；证据、期限、全部解除条件与阈值不减。
- 新完整60例、最终实际重启核验尚未执行；T-303和总目标均未通过。
- 真实已发布v1 HTML不在此次旧证据集中，只有合成旧版渲染覆盖，不冒称真实v1 HTML验收。
- 事件日历、专业证据、流动性等仍明确未知；独立审核可继续正常revise，执行必须另行核验。私有后续阶段代码未混入正式服务。

## 技术决策记录

旧版本不序列化activation默认null；v4逐项重算并验证来源SHA和全部固定条款。两个消费者保留精确Decimal字符串，不把价格或净情景转float计算。PAPER政策和实际参数不由报告代签；未知不填零，实际入退出时钟与成本须另取新原件。

## 测试覆盖说明

覆盖四类版本、三期限、方向/观望、共同证据交集、固定许可false、来源与条款篡改、冻结审核绑定、脱库JSON/HTML、PC语义与实际浏览器。完整套件其余1370项通过，失败项所在报告模块更新后108项通过；源码随后未发生行为变更。

## Git 提交信息

- 既有Q-021封存决策：`ee88804`。
- 本报告及27个实现/测试文件：`T-303: make candidate activation explicit and preserve legacy reports`，提交ID由Git记录；不推送或合并。

## 下一步

切换正式本地API/PC版本，保留旧报告兼容证明；冻结生产配置和新执行工具，另登记完整60例，逐例保存实际原件/审核/导出/浏览器及最终重启证据。T-303保持IN_PROGRESS。
