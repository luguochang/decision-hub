# Phase 3 实施计划

依据Q-017与总表T-301—303，用户已授权自主设计和持续执行。先关闭一个真实纵向期限，再开放下一期限；共享契约可以在同一任务内按独立文件并行。

## T-301：24h

1. 共享领域组：horizons.py严格Horizon/horizon_hours；BaseRateConfig/Inputs/Result的显式v2与24h规则（保留旧4h字节）；base_rate_config(horizon)；独立锚/目标/样本成熟与min60；成本模型/引用按H校时。先发布稳定函数契约，再完成实现和边界测试。
2. 预测方案组：LongWindowContext纯模型/构造与绑定助手，预测模型/聚合/绑定提示按H校验，4h保持原文；Plan v3及plan_requires_audit(version)，各自H几何与显示标签，build_plan默认1不变。只改自有模型/纯算法，不碰加载器或审核。
3. 入口运行组：请求SQLite CHECK真实迁移/API、运行窗口/所需类型按run构造PrepareStage、公开历史增量与资金费窗口、PC选择/恢复/报告展示与校验。先只公开4h/24h，不提前暴露72h；无新依赖/实网/真实库mutation。
4. 根：FORECAST/PLAN证明加载器、forecast rounds、REVIEW版本/来源说明、PUBLISH与紧凑报告/HTML长窗口说明；文档/STATUS/Git、迁移备份与实际运行统一归根。依赖共享模型的测试可先RED，待稳定接口后接通，禁止各组越界改同一文件。
5. 旧真实4h v1/v2、五份已发布4h报告、录制prompt/manifest/canonical SHA离线逐字回归；24h完整临时原生五会话→审核→发布→PC API/JSON/HTML，无factory Replay；错H/目标/配置/context在副作用前拒绝。全v3 static与影响测试、互审通过后根实际BTC/ETH24h，成功才交REVIEW。

## T-302：72h

6. 按已声明730d+25h/epoch72h锚补真实小时缺口并核至少60匹配；开放72h入口，验证UTC周末边界、未知事件/流动性披露、真实结算时钟与72h费用情景、旧4h/24h兼容。
7. 本地完整链/strict/互审后根真实BTC/ETH72h与回放/脱库/PC导出，失败保留，不把365d不足样本替换成重叠标签。报告未知边界，不宣称事件已接入。

## T-303：六组合

8. 每组合事先登记10个实际受理ID/批次与总体分母，根统一执行60真实研究；每组>=8/10且连续3合格，逐报告资格、来源/概率/成本/原生proof/持久化与PC验收。可采用同一配置的多进程独立worker锁策略，未实际验证前不并发付费。
9. 汇总各组成功/失败/退回、时延分位数、模型逻辑轮次及未知金额，完成阶段技术验收；自动/手动自然日、事件、PAPER和评分仍独立跟踪。任务按真实完成提交报告，主流程继续。

## 验证准则

- 先真实或有意义边界RED，再最小实现GREEN；不写仅复制实现的测试。
- 显式tools/v3_pyright.json strict，Ruff lint/format，模块<=400/函数<=60，无suppress。
- 每组仅明确自有文件，不Git、不付费、不写真实库；根统一保存可复核实际证据。
- 已通过检查不无故重复；最终以暂存代码独立拷贝为基准，未完成WIP不充验收。
