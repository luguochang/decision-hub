# Decision Hub v3 — 阶段与任务进度

本文件是唯一的真相来源。所有任务状态、分配、时间在此记录。

**更新规则：**
- 执行智能体：只能更新被分配给自己的任务的状态、开始/结束时间。
- 架构师：更新阶段状态、任务分配、验收结果。
- 禁止删除已有行；状态变更保留历史（追加 `→ 新状态 (日期)`）。

---

## 阶段状态

| 阶段 | 状态 | 开始日期 | 完成日期 | 备注 |
|---|---|---|---|---|
| Phase 0: 基线与基础设施 | PLANNING → TECHNICALLY_VERIFIED_WITH_EXCEPTION (2026-10-23) | 2026-10-23 | - | T-001—007技术验证通过；T-000旧完整存档待补，按用户授权不阻塞；acceptance/phase-0.md |
| Phase 1: 架构主干 | NOT_STARTED → IN_PROGRESS (2026-10-23；按阶段技术验收与用户自主授权) → TECHNICALLY_VERIFIED_WITH_LIMITATIONS (2026-10-24；真实阶段与离线验收通过) | 2026-10-23 | 2026-10-24（技术验收） | acceptance/phase-1.md；旧真实故障样本与最终交付指标另跟踪 |
| Phase 2: 普通市场 4h | NOT_STARTED → IN_PROGRESS (2026-10-24；按Phase1技术验收与用户自主授权) → TECHNICALLY_VERIFIED_WITH_LIMITATIONS (2026-10-24 04:32；实际修复后三连/PC/双导出/停服重开通过) | 2026-10-24 | 2026-10-24（技术验收） | acceptance/phase-2.md；总体6/5/1=83.33%，五自然日及自动触发观察继续跟踪 |
| Phase 3: 期限扩展 | NOT_STARTED → IN_PROGRESS (2026-10-24 04:38；Phase2技术过门，Q-017) | 2026-10-24 | - | acceptance/phase-2.md；五自然日等限制继续跟踪 |
| Phase 4: 事件研究 | NOT_STARTED | - | - | 依赖 Phase 2 |
| Phase 5: 监控与提醒 | NOT_STARTED | - | - | 依赖 Phase 4 |
| Phase 6: PAPER 闭环 | NOT_STARTED | - | - | 依赖 Phase 2 |
| Phase 7: 结果与学习 | NOT_STARTED | - | - | 依赖 Phase 6 |
| Phase 8: 交付 | NOT_STARTED | - | - | 依赖 Phase 7 |

---

## Phase 0: 基线与基础设施 (预计 3—4 天)

**目标：** git 基线、v3 代码骨架、特征仓库、回放框架、检查工具、合格研究定义。

| 任务ID | 任务名 | 状态 | 负责人 | 开始 | 结束 | 报告 | 验收 |
|---|---|---|---|---|---|---|---|
| T-000 | Git 基线与分支策略 | PLANNING → BLOCKED (2026-10-23；Q-001) → IN_PROGRESS (2026-10-23；Q-001 已批准) → BLOCKED (2026-10-23；Q-002 读取权限) → IN_PROGRESS (2026-10-23；用户批准先建 v3 基线，完整旧存档待补) | - | 2026-10-23 15:38 | - | - | - |
| T-001 | v3 代码骨架与模块划分 | PLANNING → IN_PROGRESS (2026-10-23；用户要求继续主流程) → REVIEW (2026-10-23 19:32；独立技术复核通过) | Codex | 2026-10-23 19:02 | 2026-10-23 19:32 | reports/T-001.md | 待架构师验收 |
| T-002 | 特征仓库核心（按 known_at 索引） | PLANNING → IN_PROGRESS (2026-10-23；用户授权自主设计，Phase 0 并行) → REVIEW (2026-10-23 22:48；live 与独立技术复核通过) | Codex / t002_storage | 2026-10-23 22:20（进度登记） | 2026-10-23 22:48 | reports/T-002.md | 待架构师验收 |
| T-003 | 回放框架与 cassette 存储 | PLANNING → IN_PROGRESS (2026-10-23 22:28；用户授权自主设计，Phase 0 并行) → REVIEW (2026-10-23 22:49；live 回放及复核修复通过) | Codex / t003_cassettes | 2026-10-23 22:28（进度登记） | 2026-10-23 22:49 | reports/T-003.md | 待架构师验收 |
| T-004 | v3 检查工具 (`tools/v3_check.py`) | PLANNING → IN_PROGRESS (2026-10-23 19:34；用户要求继续主流程，Q-003) → REVIEW (2026-10-23 22:14；验收通过，复核问题已修复) | Codex | 2026-10-23 19:34 | 2026-10-23 22:14 | reports/T-004.md | 待架构师验收 |
| T-005 | 合格研究定义与状态机 | PLANNING → IN_PROGRESS (2026-10-23 22:51；按用户授权统一状态契约) → REVIEW (2026-10-23 23:19；独立复核修复后通过) | Codex | 2026-10-23 22:51 | 2026-10-23 23:19 | reports/T-005.md | 待正式验收 |
| T-006 | 错误码体系与日志结构 | PLANNING → IN_PROGRESS (2026-10-23 22:14；Q-004 按用户自主决策授权采用架构契约) → REVIEW (2026-10-23 22:25；独立技术复核通过) | Codex | 2026-10-23 22:14 | 2026-10-23 22:25 | reports/T-006.md | 待架构师验收 |
| T-007 | 测试基础设施与 fixture | PLANNING → IN_PROGRESS (2026-10-23 23:21；按已复核存储接口实现临时库 fixtures) → REVIEW (2026-10-23 23:35；独立复核通过) | Codex / t007_fixtures | 2026-10-23 23:21 | 2026-10-23 23:35 | reports/T-007.md | 待正式验收 |

**阶段验收标准：**
- [x] v3 代码通过 ruff 与 pyright strict（78文件，零错误）
- [x] 特征仓库能写入与按时点读取 OKX 一份历史 K 线（真实BTC/ETH，见T-002）
- [x] 回放框架能录制并回放 mock DSH HTTP（合成原生形状，非真实模型会话）
- [x] `v3_check.py` 能检查 lint、type、import 边界
- [x] 有一个完整的单元测试示例（全v3 207 passed）

---

## Phase 1: 架构主干 (预计 2—3 周)

**目标：** 阶段状态机、检查点续跑、审计日志分级校验、自包含报告、契约集中。

| 任务ID | 任务名 | 状态 | 负责人 | 开始 | 结束 | 报告 | 验收 |
|---|---|---|---|---|---|---|---|
| T-101 | 研究主循环与 DSH 会话管理 | IN_PROGRESS (2026-10-23；Q-006) → REVIEW (2026-10-24 00:10；独立技术复核通过) → REVIEW (2026-10-24；真实隔离Host两轮上下文及停服回放通过，Q-007) | Codex | 2026-10-23 23:40（进度登记） | 2026-10-24 00:10（首次报告） | reports/T-101.md | 真实上下文已验证；待正式验收 |
| T-102 | PREPARE 阶段实现 | READY → IN_PROGRESS (2026-10-24 00:16；同Phase独立并行) → REVIEW (2026-10-24 00:26；独立复核通过) | Codex | 2026-10-24 00:16 | 2026-10-24 00:26 | reports/T-102.md | 依赖T-101 |
| T-103 | EVIDENCE 阶段实现 | READY → IN_PROGRESS (2026-10-24；进度登记，Q-007) → REVIEW (2026-10-24 01:05；真实阶段与停服回放通过，558项根集成通过) | Codex / t101_runner / t101_dsh_session | 2026-10-24（进度登记） | 2026-10-24 01:05 | reports/T-103.md | 待正式验收 |
| T-104 | 不可变存储与原件归档 | READY → IN_PROGRESS (2026-10-24 00:16；同Phase独立并行) → REVIEW (2026-10-24 00:26；独立复核通过) | Codex | 2026-10-24 00:16 | 2026-10-24 00:26 | reports/T-104.md | 待正式验收 |
| T-105 | 会话日志追加校验 | READY → IN_PROGRESS (2026-10-24 00:16；同Phase独立并行) → REVIEW (2026-10-24 00:26；独立复核通过) | Codex | 2026-10-24 00:16 | 2026-10-24 00:26 | reports/T-105.md | 待正式验收 |
| T-106 | 研究快照生成 | READY → IN_PROGRESS (2026-10-24；进度登记，同Phase独立并行) → REVIEW (2026-10-24；独立复核与551项根集成通过) | Codex / t101_dsh_transport | 2026-10-24（进度登记） | 2026-10-24 | reports/T-106.md | 待正式验收 |

---

## Phase 2—8: 待展开

## Phase 2: 普通市场4h

| 任务ID | 任务名 | 状态 | 负责人 | 开始 | 结束 | 报告 | 验收 |
|---|---|---|---|---|---|---|---|
| T-201 | FORECAST阶段—历史基率 | READY → IN_PROGRESS (2026-10-24；Q-008) → REVIEW (2026-10-24 01:42；两资产真实冻结/复算及根668项集成通过) | Codex / t101_runner / t101_dsh_session | 2026-10-24（进度登记） | 2026-10-24 01:42 | reports/T-201.md | 待正式验收 |
| T-202 | FORECAST阶段—LLM主观估计 | READY → IN_PROGRESS (2026-10-24；T-201技术复核通过，Q-009) → REVIEW (2026-10-24 02:20；真实单视角/停服Replay/脱库复算及781项根集成通过) | Codex / t101_dsh_session / t101_dsh_transport / t101_runner | 2026-10-24（进度登记） | 2026-10-24 02:20 | reports/T-202.md | 未发布；独立真实只读复核通过 |
| T-203 | FORECAST阶段—多视角聚合 | READY → IN_PROGRESS (2026-10-24；T-202本地781项/strict及独立复核通过，同Phase并行新模块) → REVIEW (2026-10-24 02:35；真实3独立会话/停服Replay/脱库复算及829项通过) | Codex / t101_dsh_transport / t101_runner | 2026-10-24（进度登记） | 2026-10-24 02:35 | reports/T-203.md | PLAN/RUNNING未发布；独立只读复核通过 |
| T-204 | PLAN阶段实现 | READY → IN_PROGRESS (2026-10-24；T-203真实技术验收通过，Q-010) → REVIEW (2026-10-24 02:57；新真实研究事前成本/停服复算及964项根集成通过) | Codex / t101_dsh_session / t101_dsh_transport / t101_runner | 2026-10-24（进度登记） | 2026-10-24 02:57 | reports/T-204.md | REVIEW/RUNNING未审核发布；独立只读复核通过 |
| T-205 | REVIEW阶段—独立审核 | READY → IN_PROGRESS (2026-10-24；T-204真实成本方案验收通过，Q-011) → REVIEW (2026-10-24 03:12；1067项/strict及真实退回暂停与停服回放通过) | Codex / t101_dsh_transport / t101_dsh_session / t101_runner | 2026-10-24（进度登记） | 2026-10-24 03:12 | reports/T-205.md | 真实revise保留，未发布/不计合格；Q-013新版本已在T-210真实approve验证，旧退回保留 |
| T-206 | PUBLISH阶段实现 | READY → IN_PROGRESS (2026-10-24 03:11；T-205技术复核通过，Q-012) → REVIEW (2026-10-24 03:37；待提交独立代码1169项/233文件strict零错误，互审通过) | Codex / t101_runner / t101_dsh_session / t101_dsh_transport | 2026-10-24 03:11 | 2026-10-24 03:37 | reports/T-206.md | 本地完整发布/重启/JSON通过；T-210已真实发布与回读，不强改旧退回 |
| T-207 | 报告HTML渲染 | READY → IN_PROGRESS (2026-10-24 03:24；T-206公开读接口专项通过，Q-014，同Phase独立渲染并行) → REVIEW (2026-10-24 03:51；241文件strict零错/23专项与独立22项通过，离线浏览器及脱库导出核验通过) | Codex / t101_dsh_session | 2026-10-24 03:24 | 2026-10-24 03:51 | reports/T-207.md | 自包含HTML/实际下载/严格原件核验；T-210真实新研究/双导出已通过 |
| T-208 | PC研究发起页 | READY → IN_PROGRESS (2026-10-24；同Phase独立依赖已满足) → REVIEW (2026-10-24 01:42；实际浏览器/根668项/PC23项通过) | Codex / t101_dsh_transport | 2026-10-24（进度登记） | 2026-10-24 01:42 | reports/T-208.md | 待正式验收 |
| T-209 | PC报告展示页 | READY → IN_PROGRESS (2026-10-24 03:29；稳定报告接口，Q-015，同Phase独立PC并行) → REVIEW (2026-10-24 03:51；53项/tsc构建、实际API契约及浏览器刷新/停止重启/导出通过) | Codex / t101_dsh_transport | 2026-10-24 03:29 | 2026-10-24 03:51 | reports/T-209.md | 合成原生主链产品验收通过；T-210真实新研究/双导出已通过，独立复核无遗留重要项 |
| T-210 | 4h普通市场端到端测试 | READY → IN_PROGRESS (2026-10-24 03:32；Q-016，同Phase运行装配先行，真实验收待PC就绪) → REVIEW (2026-10-24 04:32；259文件strict零错，修复后三次真实完整成功及独立审计/PC/导出/重启通过) | Codex / t101_runner | 2026-10-24 03:32 | 2026-10-24 04:32 | reports/T-210.md、reports/T-210-real-summary.json | 原2成功/1失败保留，总6/5/1=83.33%；五自然日另跟踪，仅技术过门 |

## Phase 3：期限扩展

| 任务ID | 任务名 | 状态 | 负责人 | 开始 | 结束 | 报告 | 验收 |
|---|---|---|---|---|---|---|---|
| T-301 | 24h期限支持 | READY → IN_PROGRESS (2026-10-24 04:38；Q-017事前契约与同任务独立文件并行) → REVIEW (2026-10-24 05:10；1322项/278文件strict零错、PC69项及BTC/ETH真实24h/独立审计/双导出/重启通过) | Codex / t101_dsh_session / t101_dsh_transport / t101_runner | 2026-10-24 04:38 | 2026-10-24 05:10 | reports/T-301.md、reports/T-301-real-summary.json | 本次2/2，累计产品8/7/1=87.50%，旧4h字节不变；72h仍关闭，继续T-302 |
| T-302 | 72h期限支持 | READY → IN_PROGRESS (2026-10-24 05:12；Q-017，隔离验证后切正式入口) → REVIEW (2026-10-24 05:33；283文件strict零错/97项影响回归/PC76项，双资产真实72h及独立审计/导出/重启通过) | Codex / t101_dsh_session / t101_dsh_transport / t101_runner | 2026-10-24 05:12 | 2026-10-24 05:33 | reports/T-302.md、reports/T-302-real-summary.json、reports/T-302-history-summary.json | 本次2/2，累计产品10/9/1=90%；两年各17544原件/79匹配，旧7份兼容；继续T-303 |
| T-303 | 六组合稳定性测试 | READY → IN_PROGRESS (2026-10-24 05:42；Q-018登记) → IN_PROGRESS (2026-10-24 06:30；Q-021封存未通过旧cohort并修订候选激活契约) → IN_PROGRESS (2026-10-24 07:13；v4上线并登记独立60例) → IN_PROGRESS (2026-10-24 08:03；Q-024授时异常封存当前批次，继续隔离研发) | Codex / t101_dsh_session / t101_dsh_transport / t101_runner | 2026-10-24 05:42 | - | reports/T-303-registration.json、reports/T-303-sealed-cohort.json、reports/T-303-activation.md、reports/T-303-registration-v4.json、reports/T-303-progress-v4.json、reports/T-303-v4-clock-seal.json | 旧12=8发布/4正常revise、48未执行独立保留；v4新已受理8/60（终止8、运行0），发布6/正常revise1/技术失败1，6份非重启检查齐、最终含重启合格0；未完成60/未过阶段，不拼旧新；金额未知；Q-024授时未验证封存，时钟合格0、52未受理保留；独立研发继续 |

## Phase 4—8: 待展开

后续阶段按总表及实际依赖展开；详细卡缺失按用户自主授权记录决策执行，不删减范围。

---

## 状态字典

- `PLANNING`: 任务卡正在编写
- `READY`: 任务卡已完成，可分配
- `ASSIGNED`: 已分配给执行智能体，未开始
- `IN_PROGRESS`: 执行中
- `BLOCKED`: 遇到问题，需架构师裁决（见 `questions/`）
- `REVIEW`: 执行完成，等待架构师验收
- `REJECTED`: 验收未通过，需修复
- `ACCEPTED`: 验收通过，已合并
- `CANCELLED`: 任务取消（需在备注说明原因）

---

## 更新日志

- 2026-10-23: 创建文件，Phase 0 进入 PLANNING
