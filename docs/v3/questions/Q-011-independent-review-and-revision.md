# Q-011：独立审核、原件核验与退回修订

- 日期：2026-10-24，Asia/Shanghai；任务：T-205，后续T-206复用审核原件核验。
- 状态：DECIDED，按用户自主裁决授权执行，不再次询问常规设计。
- 依据：总表、需求合格定义、架构REVIEW可回EVIDENCE与既有暂停契约；Q-009/Q-010。

## 采用契约

1. REVIEW先只读核当前研究、最新已完成PLAN owner、冻结证据/三视角/成本原件和完整原生成功证明，纯程序重建PlanBundle并逐项一致。不得只信cp.plan或approved布尔值，也不得以假StageContext绕归属限制。
2. 扩展既有只读加载器的显式expected_stage，默认入口不变，调用者指定真实当前REVIEW或后续PUBLISH。两次authority仍读取实际run与所消费业务键；阶段owner、父链和原件检查保持。
3. 审核由ModelTurnExecutor的独立槽review:independent完成，默认新session，不复用证据或任何预测会话。prompt包含已核验计划、当前证据和compact概率/成本来源，不放全年训练样本或审计journal。审核可看三视角结果以评价方案，这不改变三视角相互隔离的要求。
4. 模型只返回verdict(approve/revise)、非空summary与findings数组。每项含severity(critical/major/minor)、非空message以及evidence_source_ids（可空；非空须为本轮实际来源）。revise必须有finding；approve不能同时带critical/major。数值、来源、时钟和成本由程序核验，模型不能回写价格或概率。
5. 保存ReviewDecision：研究身份、输入manifest SHA、方案/预测/成本/证据SHA、独立session/request/cassette/turn/end_seq及原答。原件先保存、日志先追加再解析；缓存不能跳过原答重验。解析或引用不合规用既有REVIEW_REJECTED，保留真实原答，不默认批准。
6. approve返回PUBLISH；revise保存具体问题后返回EVIDENCE，由既有runner暂停规则停在该点，不在一个调用里自动再花钱重跑。执行智能体可依据已授权范围本地复现/修复后自主决定续跑；其它明确任务继续，不再因常规裁决阻塞主流程。退回不计合格研究。
7. 新审核轮先按内容SHA去重归档旧review并清当前业务结果；原始模型槽及segment/history仍交公共执行壳。恢复同输入只Replay成功原答，未知受理只观察；旧审核不得冒充新方案审核。
8. 后续PUBLISH还须反查最新已完成REVIEW owner、相同输入/方案、独立会话以及原生approve成功原件。报告行和文件存在、读取/导出以及PC展示均需实测，不能把模型approve等同于完整交付或14天合格指标。

错误码分层：REVIEW_REJECTED仅用于模型审核原答的schema、引用或verdict/问题严重性自相矛盾。上游owner/stage/原件损坏/缺特征保留原STAGE_TRANSITION_INVALID、REPLAY_MISMATCH或FEATURE_NOT_FOUND；Stage不统一包装这些错误，DSH timeout/cancel同样保留原码，避免把程序/基础设施问题误计为模型审核拒绝。

## 必须验证

程序坏方案/坏来源在模型调用前拒绝；独立session与role输入绑定；approve/revise与严重问题一致性、未知引用/空理由/extra字段拒绝；NaN不能序列化成null后接受；未知受理/落盘失败/坏业务恢复不重发；旧整套审核回滚、新PLAN或FORECAST owner不一致拒绝；退回确实停EVIDENCE、不自动付费第三轮；快照和独立原件回放可核验。真实一次验证由根统一执行，失败仍按真实录制RED/GREEN规则。
