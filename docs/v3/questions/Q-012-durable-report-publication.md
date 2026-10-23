# Q-012：持久化发布、只读导出与崩溃恢复

- 日期：2026-10-24，Asia/Shanghai；任务：T-206，后续T-207/T-209接入。
- 状态：DECIDED，按用户自主裁决授权执行。
- 依据：总表PUBLISH交付物、需求可读可存、架构Reporting与Q-011。

## 采用契约

1. PUBLISH先load_review_inputs(expected_stage=PUBLISH)，完整核所有父原件与重建方案。另核最新completed REVIEW owner及父链、review:independent当前segment/immutable intent/输入prompt/真实baseline与原生Replay成功，逐项重建ReviewDecision，仅真实approve可发布。拒绝靠approved布尔值、旧review回滚或模型缓存自证。
2. business_sha256由研究身份、当前verified输入manifest、plan SHA与完整review SHA稳定导出，不使用增长中的检查点/日志或新clock。report_id由该SHA确定；reports UNIQUE(run_id)+PRIMARY KEY(report_id)，保存业务绑定、review owner、快照body/file SHA与长度、created_at；不设置可变发布状态。行禁止UPDATE/DELETE/替换，重入须逐项一致。
3. 文件data/v3/reports/<snapshot body SHA>.json，使用既有create-only、flush/fsync与严格快照验证。snapshot保留真实PUBLISH/RUNNING捕获状态，不提前伪造DONE；对外发布metadata依据真实数据库终态。全部selected来源观察、训练manifest、成本manifest/政策/quote与本轮EVIDENCE/3视角/REVIEW五会话日志均入快照；after-asof模型执行日志保持session_logs，不伪装成asof前市场artifact。
4. 顺序：原件/审核核验→查本run既有candidate→若无则build/write snapshot→插入不可变candidate行→CAS写cp.report_id→StageResult DONE。现Runner同事务完成attempt和PUBLISHED/DONE后才公开。无行时文件失败不造记录；文件成功而行失败允许不公开孤儿文件，保留原件不清理。行成功而终态前崩溃时保持隐藏；恢复核相同business后复用原行/文件/generated_at，不覆盖、不重跑模型。
5. ReportStore内部candidate_for_run仅用于恢复。公开get/list必须同SQL JOIN真实run.state=published、stage=done且json_extract(checkpoint_json,'$.report_id')匹配；读取还校验文件/快照/业务绑定。不因行存在、检查点有ID或模型approve就报告已发布。无记录/未终态返回未找到；损坏文件保留REPLAY_MISMATCH等原码。
6. GET /api/v3/reports/{id}返回compact业务视图：身份/时点/概率/多空方案/证据/审核与明确PAPER、未校准、理论价标签，不下发全年训练样本或journal作首屏。GET /api/v3/reports/{id}/json下载完整自包含快照；HTML由T-207提供。只在真正published且文件可读时返回报告。API health维持lazy，不因健康检查打开DB。不得提前标pc_readable/qualified为true。
7. RequestProgress中的report_id须经过同一可读发布验证。阶段完成不等同全部合格条件：PC阅读/重启、JSON/HTML导出后续实测，稳定性自然时间指标另计。

## 验证与现场限制

先本地RED/GREEN覆盖拒绝旧/假/未完成审核、未知或坏原件、单向独立会话证明、两个authority间改变；不可变行/文件、重复发布同ID、文件/SQL/CAS/终态四边界崩溃、pending不可见、恢复复用、错终态/ID/文件损坏；migration与API导出脱库验证。

T-205真实独立审核按预期退回，现研究停EVIDENCE/RUNNING。继续实现T-206，不把该研究强制推进发布。实际批准前，真实发布/PC验收必须明确未执行。真实finding修订另记录Q-013，先本地录制复现/修复后才能再做付费验证；旧方案和原答保留。
