# 原PAPER全期限增量迁移计划（尚未实施）

2026-10-26。覆盖T-601—T-606及原总控T05/T07的原PAPER入口，不代替10笔真实价格模拟成交、退出结算与恢复验收。当前Main normal73226独占，不能在其终态前写Main。

原14路径包b51ce0f…83a2e仍是历史资产。当前Main有两份生产源已前进：manual_execution包含callback_source_lease_scope、同session读取与执行优化；PerpetualAdvicePanel包含当前Phase7 V2评分/可靠性展示。不能覆盖整个旧after。当前Main其它六份生产源与包before匹配；D部分后端不同，运行前必须用Main的实际物理基线和依赖。

目标是沿原prepare→guide→display→intent→原队列执行→保护→结算/读取，把horizon绑定扩到4h/24h/72h。4h的旧context/display/intent原canonical bytes保持；长周期在identity显式携带horizon，拒绝跨周期目标、回执与重试内容替换。保原账户/owner/quote5s/权限/未知ACK和全部成本/保护检查，不放宽预算。ManualExecutionIntent仍financial_qualified=false、policy_authority=user_explicit_paper_simulation，不因允许PAPER冒称金融合格或开放LIVE。

白名单为原八份生产文件：ports/perpetual_manual_execution.py，application/perpetual_manual_execution.py、event_scenario_manual.py、perpetual_manual_input_guide.py，apps/hub_api/perpetual_manual_paper_routes.py，原PC api/perpetualManualPaper.ts、product/PerpetualManualPaperPanel.tsx、product/PerpetualAdvicePanel.tsx；实际相对路径沿包。先只在D按当前Main基线重放最小horizon delta；不得重写当前执行事务或Phase7展示。新回归放独立tests/decision_product/test_paper_horizon_identity.py、对应原PC新的horizon测试文件；原既有断言保留。本报告为允许计划文件。

先RED验证当前24h/72h端口/能力拒绝及原4h字节golden，再最小实现；验证普通和事件的真实身份过滤、回执绑定/丢ACK/跨周期拒绝与输入guide，最后以私有SQLite和原执行器验证保护、资金费未知/结算与重启。不得用短技术退出证明长周期财务结果，合成行情不计真实成交。既有源的类型债单列，新增代码strict/Ruff零诊断。

本次只完成只读清点和逐字前像，未运行PAPER/测试、未改生产源、未新建账户或提交订单。精确14行SHA及Main前像在D:/DecisionHub-v3-development/evidence/legacy-sdk-review/paper-horizon-current-audit01/receipt.json。Root随后按主线/事件节奏释放实施，所有最终门保持。
