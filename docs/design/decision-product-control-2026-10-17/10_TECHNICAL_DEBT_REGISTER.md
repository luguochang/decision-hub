# 技术债台账：跨层业务阻断与关闭证据

**2026-10-18执行状态：用户已批准review-5并启动实施。当前D1及证据见[实施记录](EXECUTION_LOG.md)和[执行合同](execution-contract.json)；下文2026-10-17的暂停描述属于设计审查时点，不代表当前目标暂停。**

日期：2026-10-17。状态：**静态审查与设计修订；实施暂停。** 本轮只读必要源码、原件和设计并修改文档，没有运行产品、研究、测试、构建、安装或提交。总控与唯一实施顺序分别为[00](00_MASTER_CONTROL.md)和[05](05_IMPLEMENTATION_PLAN.md)；架构边界见[01](01_CAPABILITY_TRACEABILITY.md)/[07](07_ARCHITECTURE_REPAIR_BLUEPRINT.md)，对抗反例归[11](11_END_TO_END_DESIGN_CONTRACT.md)。本台账不创建新目标、不另起工单系统、不删除F/MR/G/E/V/I或历史分母。

## 2026-10-18 D1实施增量（整项均未关闭）

### BTC-05 实测补充（2026-10-18 13:10 UTC）

- **TD-02/14：基础采集与研究可恢复性未贯通。** 13:08:09调用可见分钟线年龄189秒，超过180秒门；此前采集ReadTimeout，下一批8.7秒后才入库。拒绝过期数据本身正确。baseline按代码应汇总真实失败给模型，但本次HTTP503在模型前终止，底层异常未记录；不能把503单归因过期或推定锁故障。真实临时SQLite两distinct请求并发反例已取得单次RED：完整认证在BEGIN IMMEDIATE之后，第二请求实际SQLITE_BUSY。该反例证明机制，不能冒充取得本次503原异常栈。修复方向为锁外完整认证、writer精确复核与新鲜权限，不放宽freshness、不回填未来材料、不全局串行模型。证据：`D1/BTC-05/stale-source-review.md`、`parallel-admission-red.txt`、`terminal-cause-metadata.json`。
- **TD-01/12：PC失败说明丢失。** 完整失败页显示英文系统兜底和“执行原因：失败”，未优先解释结构化`research_baseline_http_refused`。窄修复复用现有中文映射，未知原因不猜SDK/网络/数据过期；cancelled终态优先。原文仍在原始记录，需实际页面回读验证。

| 归属 | 实测问题与用户影响 | 当前修复及证据 | 剩余门 |
|---|---|---|---|
| TD-01／首次模型上下文 | BTC-01真实基线含行情过期错误后，首次上下文漏恢复说明而校验器要求它，1500/2302bytes不一致；模型提交被本地guard拒绝 | `BTC-01/native-context-failure.json`封存真实原件；candidate-03统一共用说明生成函数，认证baseline→SDK事件形态→验证的7项回归先红后绿，独立静态审查通过；BTC-02真实SDK guard通过且Provider HTTP200/首块通过，后续工具交付超时仍使整链失败 | 修复前红/后绿、篡改仍拒绝；新固定候选真实模型→独立审核→报告/Action→PC。此前没有覆盖此Host roundtrip，不能拿旧V1读取用例代替 |
| TD-01／原生工具交付期限 | BTC-02显式65s原生包装先超时；同call后端138s后成功入库，但native只有错误回执，下一pre-step因可信交付差集被拒绝；不是远端模型故障 | 真实首因见`BTC-02/native-idle-first-cause.json`；两路交叉审查后，正补认证catalog原Task deadline与managed工具观察期；官方SDK65s超时→两次压缩→真实guard拒绝已复现RED | managed长工具真实成功回执→下一protected输入确含原件，负控晚成功仍拒；再用新固定候选取得报告/Action/PC整链成功。不得放宽证据guard或禁用压缩 |
| TD-02／启动注册 | 两个研究Worker在已有组件注册的`BEGIN IMMEDIATE`因SQLite争用退出，heartbeat离线；同窗口其他写路径也锁失败 | candidate-02先在独立读取会话认证已有相同版本；缺失仍原写锁内重查。真实竞争测试先红后5 passed，父版本/CAS关联2 passed | 固定候选正常启动及真实研究；全局长锁持有者尚未证明，不能宣称共享争用整体解决 |
| TD-12／请求恢复 | 请求仍为queued、关联Run已failed/cancelled时，PC显示失败却永久禁用更新 | candidate-02按Run终态解锁新命令；pending/claiming/running仍锁定；同文件27 passed | Chrome实际点击、同command回执和新Run最终回读；不等于新current view已实现 |
| TD-02／历史安装全库覆盖 | 可选全库审计发现118条V3选择/75个唯一安装身份中19个未被当前retained registry精确覆盖；不等于原报告数据丢失 | `candidate-04-v3-capture/selected-installation-missing-audit.json`保存真实差集；当前03 exact installation capture已封存。原candidate03正式构建未启用该额外全库审计，root误扩当前前置后已纠偏 | T08按实际需要保留/恢复这些历史安装并分别验收；未覆盖保持明确。不得声称当前候选已签全部历史重建；不扩当前D1工具时钟修复 |
| TD-02／准备成本 | 首次正式构建14分31秒，UI/Host各仅构建一次；source_count=47504。准备栈还显示同一CPI原件在单次validate可能完整HTML解析8次 | 构建和准备栈存于`artifacts/decision-product-core-20261018/D1`；只读定位，不把这次启动失败归因于未经证明的某个长事务 | 仅在直接阻断当前切片时改造；原件身份及PIT校验保留，不加全局认证缓存或降低数据能力 |
| TD-02／BTC04核心准备阻断（当前P0） | candidate05仍在原Task截止11:42:44失败，报告/Action均无；首model-binding RO认证27.486s而post rows0.311s，首技能callback434.23s。单次真实owner栈处于CPI历史解析/情景重建；每row checkpoint另重复DB fence/解码，实际次数未测 | `BTC-04/terminal`、`terminal-cause-metadata.json`、`critical-path-review.md`、`callback-preparation-review.md`与`execute-callback-owner-stack.txt`。post批读仅证明局部边界，不能声称整条准备改善。当前实施RO快照内复用既有事件原件读法、分开cheap abort与必要完整fence；源码改前已严格capture当前05 | 实际skill原准备路径证明缓存仅限物理snapshot、原件篡改仍拒、取消仍不能commit；再取得真实报告/Action/PC。不删历史数据/研究轮次，不放宽Task期限，不以直接单元通过替代用户链 |
| TD-02／Gateway阻塞异步循环 | 当前真实execute路径的临时SQLite直接反例中，同步认证阻止独立async timer运行；基线间隙共373.361s是已测时序，不是已测持锁总时长 | `BTC-04/admission-preparation/red-execution.json`干净预期RED；正将完整同步准入/预留放入同线程拥有会话的工作块，保留adapter原loop与精确取消归属 | timer/另一声明wave可前进；取消、截止、旧幂等行及hash/gen守卫仍正确；不能只包to_thread留下迟到reservation或误取消别人的行 |


## 1. 如何使用和关闭

台账只收录会阻断明确用户流程、造成跨层语义错误或重复工作的16项。既有代码不等于全链已验；候选补丁不等于当前正式部署。债项状态采用四列，允许“已发现、已设计、有部分候选、整项未验证”同时成立。静态事实是发现证据，不能升级成运行验证。

- **P0**：真实主线无法交付，或新增核心需求根本不能由现合同表达。P0必须随第一项相关切片解决，不代表可以扩大实施授权。
- **P1**：会使建议、监控、评价、学习或恢复失真，相关能力开放前必须解决。
- **P2**：可在明确受限能力内延期的扩展债，不成为早期可见建议的前置。

每项关闭须绑定同一候选版本/合同版本、直接场景的输入与失败原件、迁移/回滚回执及05任务记录。依赖项可以先完成其必要子范围；不得因为本台账互相引用而把全仓重构变成一个不可交付的大任务。数值SLA、金融资格、方法有效性分别按02/03验收；本文没有新运行成绩。

路径缩写：`K=packages/kernel/decision_hub_kernel`，`A=K/application`，`D=K/decision`，`P=K/persistence`，`R=packages/runtime_adapters/dsh_runtime`，`H=extensions/dsh/decision-hub/src/host`，`UI=apps/decision-desk/src/product`。位置基于本轮当前工作树；符号是长期定位依据，行号仅辅助。核源排除了`*_versions`、依赖与产物扫描，历史release只读取具名原件。

| ID | 问题与严重度 | 已发现 | 已设计 | 候选实现 | 已验证 |
|---|---|---|---|---|---|
| TD-01 | 运行身份、阶段时钟与首因混合，P0 | 代码＋release32失败原件 | 03/07 | R33有局部修复；整项未完 | R33窄门历史证据；当前正式全链未验 |
| TD-02 | 不可变原件重复认证拖入交互路径，P1 | 代码结构；增量耗时待测 | 03/07 | 未登记整项候选 | 未验证 |
| TD-03 | API/Worker/Kernel逆向耦合，P1 | 静态import和类判断 | 01/03/07 | 未登记 | 未验证 |
| TD-04 | 预算耗尽压掉已有合格成果，P0 | 判定顺序可直接构造 | 02/07/08 | 未登记 | 未验证 |
| TD-05 | 全局一次复核挡住修订重审，P1 | TS gate＋DSH profile | 07/08 | 未登记 | 未验证 |
| TD-06 | 角色、追问与上下文没有完整可恢复闭环，P1 | 现有路线/限额与映射 | 07/08 | 已有部分基础；新合同未登记 | 新合同未验证 |
| TD-07 | 事件调度共享lane，积压/恢复责任不够显式，P1 | 包装顺序；全局饥饿未实测 | 03/07 | 既有独立channel/join保留；新切口未实现 | 新切口未验证 |
| TD-08 | SourceAvailability未把真实覆盖与市场能力闭合，P1 | registry/health/market目录职责分散 | 02/03/08 | 原服务已有；统一合同未登记 | 新市场能力未验证 |
| TD-09 | CPI假设侵入通用事件，事件概率尚未走到资产/行动目标，P1 | CPI专用读法、表约束、显式null与宏观缺口 | 02/03/07/11 | CPI基线已有；family binding与条件传导未登记 | 新传导/其他事件全链未验证 |
| TD-10 | 事件/阶段、三期限及市场的学习选择/资格身份不完整，P1 | 24h硬编码和pointer键 | 02/03/08 | 24h基础已有；新选择集未实现 | 新选择集未验证 |
| TD-11 | 学习DSL能力与宣称的进化范围不一致，P1 | 固定三节点校验 | 08 | 有限候选/消费基础已有 | 历史局部；当前正常闭环未验 |
| TD-12 | 当前建议缺统一适用性/冲突投影，P1 | 多入口及spot/期限过滤 | 03/04 | 新current view未登记 | 未验证 |
| TD-13 | 现货long合同无法表达双向建议，P0 | schema＋policy＋query＋UI | 01/02/03/04/07 | v2未实现 | 未验证 |
| TD-14 | 永续短仓报价/成本/纸面风险缺专用实现，P0 | spot-only quote/accounting | 02/03/07 | perp会计未实现 | 未验证 |
| TD-15 | Run、发布、派送与用户可见仍可能被混为完成，P1 | 完成后hook及独立回执 | 03/04/07 | 既有补偿已有；全状态投影未完 | 历史受控范围；当前整链未验 |
| TD-16 | 事实告警/迟到建议与事前机会分母未统一交代，P1 | fact_change与终态后发布 | 02/03/04 | 原记录已有；全分母/时效投影未完 | 新协议未验证 |

## 2. 具体债项

### TD-01 运行身份、阶段时钟与首因混合（P0）

**事实与位置：**`R/web_runtime.py::DshWebResearchRuntime`经`web_host_client`与TS Host通信；`H/model-dispatch.ts:76–99`已在delegate处启动模型窗口，但`H/provider-input.ts::recordedProviderStream`仍在yield finish前await `saveFinish`，其finally才观察stream_finished。`H/bridge.ts`负责watchdog释放。release32的[BTC_FAILURE_ROOT_CAUSE](../../../artifacts/decision-product-v1/core-main-flow-20261015/release32/BTC_FAILURE_ROOT_CAUSE.md)记录准备约428秒挤占原600秒窗口及首因被次生读取错误遮蔽；R33已有起点/双空分类候选，不能重报为完全未修。

**用户影响与根因：**用户看到模型超时却无法知道是准备慢、Provider慢还是落盘慢；恢复可能重做已结束研究。request/run/generation/session/native终态和业务终态跨进程交错，计时边界与身份所有权没有完整闭合。

**修复边界：**保留现有runtime port和持久身份，按prepare、Provider、receipt、publication分段；Provider finish有证据即停止Provider计时，回执pending保持独立。首因追加保存；恢复使用原request/generation，禁止新建模型调用掩盖落盘失败。**依赖/归属：**T01/T02，随行TD-02/03与03生命周期合同。

**直接验收：**一条真实组件成功、一条Provider原始失败、一条Provider完成后回执超时；三者公开stage/首因正确，第三条恢复不增加Provider调用。**迁移/回滚：**新增阶段投影可回退读取旧状态；不得改写旧native原件或从时间戳猜阶段。候选R33原件单独保留，新adapter回退仍拒绝身份漂移。**状态：**见总表，整项未验证。

### TD-02 不可变原件重复认证拖入交互路径（P1）

**事实与位置：**`A/provider_input_receipts.py::_record_in_source_scope:790–813`每次回调经`prepare_originals`和`_prepare`认证，input/emission/finish均调用这条路径；`apps/hub_api/research_proof_request.py:91`注明轻量检查不替代完整Task/source/PIT/permission proof。`H/provider-input.ts`对emission/finish同步等待。现结构能证明重复准备路径，不能未经分段测量给出加速倍数。

**用户影响与根因：**一次取证可能在后续读回执时反复消耗准备成本，挤压事前发布窗口。不可变内容验证和随时变化的权限/租约检查共用过宽路径。

**修复边界：**按build/closure hash、validator/schema、原件ref/hash与选中输入冻结最小读集；只复用不可变解析/认证。权限、cancel、owner、lease/generation、有效时点仍在副作用前新鲜检查；Windows source lease/句柄不能跨操作证明时仅操作内复用。**依赖/归属：**T01/T02，TD-01；03封存闭包合同。

**直接验收：**同原件重复回调复用内容认证，篡改hash或撤销权限仍拒绝；记录writer_wait/original_read/source_capture/commit及读文件数，证明没有扫描无关历史目录。**迁移/回滚：**先同输入核对新旧认证等价，再启用缓存；不等价即关闭复用退回原路径，已认证回执不授予新授权。**状态：**已发现/已设计，候选未登记、未验证。

**维护边界补充：**仓库`artifacts/`与`packages/kernel/*_versions/`及嵌套版本目录包含大量代码副本；活动代码审查/封存不能默认从仓库根递归发现全部副本，亦不能删除归档来掩盖成本。按03 §10.8使用明确活动根与选中版本闭包，archive按精确ref、索引/分页、引用与保留政策读取。验收增加“活动输入相同、无关归档增加，认证读集不增长”的反例；实际被选择的历史版本仍须认证。磁盘/WAL/文件数增长有owner和指标，超限时停止新增工作并给可恢复原因，不能静默丢失失败原件。

### TD-03 API/Worker/Kernel逆向耦合（P1）

**事实与位置：**`A/action_research_reader.py:221–224`导入DSH mapper及私有`_sdk_run`；`A/market_risk_data.py:17–18`导入OKX和RawBodyArchive；`apps/hub_api/main.py:45,1989`导入Worker装配；`apps/hub_worker/composition.py:866`及`main.py:222`反向导入API bootstrap。composition的846/889/915行按`DshWebResearchRuntime`具体类授予能力。

**用户影响与根因：**改一处runtime或来源要同步改行动/启动层，局部可用难以证明组合可用。配置装配、供应商解析、业务事务三个职责交错；现有execute Protocol不能描述prepared-context/skill-delivery能力。

**修复边界：**中立`packages/pilot_runtime/bootstrap/`共享构造；Kernel `ResearchSourceVerifier/CanonicalDecisionSource`规范来源；adapter封装DSH原件，市场采集/存储由composition注入。保留受控Session与既有事务owner，不作全仓仓储化。**依赖/归属：**T02＋必要T01，后续T03/T04复用。

**直接验收：**API/Worker各自装配同一冻结配置，无互引启动副作用；真实DSH输入的旧/新规范化结果一致；不满足能力的runtime在composition具名拒绝，不到发布才失败。**迁移/回滚：**先搬行为保持签名，再切import；旧runtime/version reader保留；撤回新装配不迁移或重算旧Action。**状态：**已设计，未实现/验证。

**维护边界补充：**03 §10.8固定Session、HTTP客户端、Graph saver、native stream、watchdog和同步线程的创建/关闭owner；多worker不能共享Session或把取消await当writer已停止。07 §2.3规定更换runtime只影响adapter/组合和规范来源，新增事件不改Graph/DSH核心循环。重复出现相同跨层失效时按00停止发布并修订owner/合同，不以继续增加包装层作为关闭证据。

### TD-04 预算耗尽压掉已有合格成果（P0）

**事实与位置：**`D/research_quality.py:319–334`先判`not budget_available`再判`full`；`A/research_quality_projection.py:91–106`对工具、角色、轮次、成本使用`>=`。故刚好最后一次调用得到完整内容时也会进入unresolved/research_only，属于静态可推导逻辑，不是本轮测试结果。

**用户影响与根因：**系统已获得有用研究却不给相应方案，表象像判断不足。继续工作的资源资格与已有成果的内容/真实性资格共用一个状态。

**修复边界：**质量合同分别输出内容判定、发布资格、可否继续；预算只阻止新增工作。取消、截止与真实性仍独立限制发布；未知费用不变成中性市场方向。**依赖/归属：**T04＋T01直接回归，TD-01有效时点和TD-05复核绑定。

**直接验收：**相同完整候选只改变remaining budget至零，内容判断不降级；过截止、取消、无复核仍按各自规则阻止新发布，不能用“内容完整”绕过。**迁移/回滚：**新quality schema/reader并行，旧结果原样读回；关闭新判定只影响新Run，不覆盖已有报告概率。**状态：**已设计，未实现/验证。

### TD-05 全局一次复核挡住修订重审（P1）

**事实与位置：**`extensions/dsh/decision-hub/src/final-review-gate.ts:781–785`要求generation=1并拒绝已花费reviewer attempt；`R/profile.py:352–368`将失败/拒绝/未完成都算一次，修订后只能research-only。已有独立reviewer真实能力需要保留。

**用户影响与根因：**反证推动候选改好后无法得到新独审；若绕过则旧回执可能错误批准新方案。复核次数按整个执行窗口记账，没有按候选hash、attempt、证据集区分。

**修复边界：**候选v1→challenge→补证→v2→独立review-v2；同候选重复回调幂等，新尝试仍受总预算与期限约束。reviewer只读，新增采集交回合法任务。**依赖/归属：**T04，TD-04/06及08角色合同。

**直接验收：**v1被反证拒绝，v2可新审；替换candidate hash、移用旧证据/回执均拒绝；超预算后只保留实际资格。**迁移/回滚：**新版profile与gate同组启用、冻结在新Run；旧Run继续其旧语义；回退新准入不重审/改写旧版本。**状态：**已设计，未实现/验证。

### TD-06 角色、追问与上下文没有完整可恢复闭环（P1）

**事实与位置：**`D/research_loop.py:174–230`将无法映射旧requirement的free-form limitations保留却可能sufficient；`R/profile.py:306,321`已有并行上限和specialist；`A/research_context_selector_v3.py:153–175`裁剪非protected项，protected超限报错。不能据外图只有research_round就说没有多Agent，也不能把全部输入都描述成静默丢弃。

**用户影响与根因：**影响动作的根因问题停在文字里，后轮既不知道缺什么，也可能重复已有研究；必要反证与上下文裁剪的优先级未形成可回读合同。

**修复边界：**08 RolePlan/RoleTask/RoleResult、InquiryProposal与不可变RequirementRevision，以及每轮context manifest；按必要能力启用角色，合法范围内补证，保存选择/遗漏/复用理由。Graph负责续轮，DSH负责轮内执行，不建第二主管。**依赖/归属：**T04，TD-05/08；学习选择按TD-10逐能力启用。

**直接验收：**新问题改变方案时生成具名修订并实际取证；无capability返回具体缺口且不假称解决；恢复复用已完成角色，核心反证可回原件。**迁移/回滚：**原Task/request hash不改，新增revision在后继envelope引用；旧reader继续可读。关闭新角色规划仅拒绝新profile，不把尚未执行任务写为已完成。**状态：**基础已有，新合同未实现/验证。

### TD-07 事件调度共享lane，积压/恢复责任不够显式（P1）

**事实与位置：**`A/scheduler.py:363–433`已有独立channel；`apps/hub_worker/event_scenario_tick.py:14,51`包装risk_enhancement_tick，内部先forecast/lifecycle再await original；同步任务取消时join已存在。这里发现的是共享批次/诊断的结构耦合，没有新证据声称整个系统全局串行或已经发生长期饥饿。

**用户影响与根因：**新研究/历史回填积压时，关键条件多久复查、谁负责过期任务不够明确；配置cadence不等于实际完成间隔。任务种类隐藏在包装函数，有限批次、排队年龄、优先级和恢复身份未统一表达。

**修复边界：**显式登记事件forecast与monitor/outcome工作，保留scheduler/持久claim；设置批次和并发上限、合并键、过期/重试策略、普通队列公平性。保护既有仓位/已发布条件优先；长深研异步继续。**依赖/归属：**T02/T05，TD-01/15；不创建新消息平台。

**直接验收：**慢采集＋SQLite竞争＋重启的一次场景中，快监控持续推进，队列年龄可解释；旧writer未结束不得接替，不出现第二模型调用/重复触发。**迁移/回滚：**先影子登记任务身份，单owner切换lane；回滚必须停新准入并等当前owner退出，不让旧包装与新lane双跑。**状态：**已有恢复基础；新切口未实现/验证。

**多事件补充：**03 EventFamilyBindingV1的occurrence/stage与job identity共同决定到期、重试和停止。FOMC声明完成不能取消发布会阶段；同日CPI/PCE/就业事件不能以日期或family覆盖彼此。业务stage时钟与模型deadline分开，晚到/改期追加原件；过期任务记录missed/unknown并交结果责任，不无限轮询。慢事件不得阻断已发布行动保护；这些反例归T03/T05/TD-09，仍复用既有scheduler。

### TD-08 SourceAvailability未把真实覆盖与市场能力闭合（P1）

**事实与位置：**`packages/provider_adapters/research/source_registry.py::query_sources:138`过滤license/audit/allow标志；类文档明确registry不fetch、不决定证据质量。`A/source_ingest.py::health_all`与采集回执属于另一来源；`A/market_scope.py`同时有perp研究目录与受限现货准入。源码未显示一份已落地的SourceAvailability可将声明能力、真实时效和目标用途一并冻结。

**用户影响与根因：**“源被允许”容易被解释成“当前有适合此合约/时点的可用数据”；现货价、perp标记价、日频宏观、单点OI可能被错误互替。权限、连接状态、内容覆盖、市场类型和PIT分散，没有按决策用途形成快照。

**修复边界：**03 SourceAvailability按source/capability/instrument/venue/price basis/时间精度/覆盖窗口保存expected、observed、freshness、rights、缺口影响与原件refs；08角色按它规划，不把声明健康当新证据。缺共识不冒充共识，缺OI历史只允许水平描述。**依赖/归属：**T03，支撑T04/T05/TD-14。

**直接验收：**同一授权源返回空数据/过期现货/日频背景时仍分别标明限制；perp mark需求不被spot trade满足，PIT禁止未来修订；缺关键输入只降低受影响用途。**迁移/回滚：**旧source/health数据原样保留，新快照追加；没有可证明known时间的旧数据留unknown；回退新能力只关闭相关目标，不删除原件。**状态：**已有分散基础；新合同未实现/验证。

### TD-09 CPI假设侵入通用事件，事件概率尚未走到资产/行动目标（P1）

**事实与位置：**`A/event_scenario_snapshot.py:86–87`的asset_reaction_probability和strategy_net_profit_probability明确为None；`A/event_macro_context.py:82`保留日频背景与调查共识/事件定价未绑定缺口。现CPI基线回答相对前值的事件结果，不能当资产涨跌或策略胜率。

`ports/event_scenario.py::EventDistributionSpec`只允许cpi/fomc，`FrozenEventScenarioBase`只允许公布前发布；`A/event_lifecycle.py::_realize_due`直接过滤BLS源，`A/event_realization.py`直接使用CPI band。`P/event_scenario_records.py`、`event_realization_records.py`限定非空月度reference_period，日slot不能表达通用阶段。因此其他事件的目录/日历存在不证明完整支持，也不能只给enum加pce/nfp就完成扩展。

**用户影响与根因：**用户可能读到精确事件概率，却得不到为何做多/做空及何时改变。事件结果、市场预期差、资产响应、净行动结果缺少可估计、可检验的目标传导。

**修复边界：**按02分TargetSpec、ProbabilityEstimate/ModelBinding与ActionComparison；透明频率基线保留，稀疏样本显示支持度并给具证研究估计/规则方案。本次02选定的`event_conditional_multinomial_ridge.v1`单独版本化并公开加性/收缩假设，不用基线填空伪称格内有样本；未来候选独立比较。**依赖/归属：**T03/T04，TD-08/13/14，02为数学唯一规范。

沿`packs/crypto_macro`新增版本化EventFamilyPackV1、EventFamilyBindingV1、EventAgendaSnapshotV1，具体字段/port/adapter/表迁移由03 §10.7固定，07 §2.3约束变更范围；不新增插件框架或活动指针。首产品的CPI/PCE/完整就业/FOMC登记、阶段研究、修订、建议、监控与结果，以及02定义的加密原生事件和有界扩展宏观入口在T03–T08内贯通，各自专用统计资格如实标记；T09保留新资产与更多专用模型。共享事实/原件，参数/标签/资格按事件族及阶段、资产/目标/期限/conditioning隔离；多事件agenda使用明确联合/条件语义。

**直接验收：**同事件概率、不同共识/状态或资金费假设，能指出资产/动作排序为何变；仅p_down不足以输出short净盈利概率；缺样本不是默认50%或全体等待。**迁移/回滚：**新target/method hash与旧CPI原件并存，历史不重标；撤回候选方法退回本目标合格baseline或具名缺口。**状态：**事件基线已有，新传导未实现/验证。

补充直接门：CPI旧原件仍能精确读回；PCE不调用CPI专用算法；就业首次发布/修订可区分；FOMC阶段各有时钟且发布会未到不假称完成；两个重叠事件不覆盖目标、不直接相乘概率。新family binding/表索引迁移只能从可证明原件映射，未知保留unknown，旧hash不改；注册与结构校验本身不授金融资格。关闭须记录各族支持范围，不能用一个CPI成功结清整项。

### TD-10 事件/阶段、三期限及市场的学习选择/资格身份不完整（P1）

**事实与位置：**`A/research_skill_selection.py:197–207`用run/role建key、body固定24h；`research_skill_trial_selection.py:135–136,217–218`固定24h；`component_registry.py:236,290`pointer按kind/component_ref/scope_id。`D/action_research_policy.py:78`仍是30m/24h/72h。仅增加4h枚举不足以改变这些消费者。

**用户影响与根因：**三期限页面可能共享不适用的方法或回滚互相覆盖；现货经验也可能错误获得永续资格。目标实例、稳定目标family、运行选择和发布pointer的粒度不一致。

**修复边界：**08 SelectionSet按scope、target family、horizon冻结成员；family包含市场/品种/场所/价格基准等定义，排除本次事件日期；本次完整target hash另绑结果。4h/24h/72h分别选择/消费/资格/回滚。研究可先使用各自合法baseline，自动学习逐期限开放。**依赖/归属：**T06＋T04消费者＋T03目标；TD-09/13。

**直接验收：**4h晋升/回滚不改变24h/72h；spot包不能凭资产名授权perp；一个成员实际使用只计该成员consumed，同次采集可以共享原件。**迁移/回滚：**保留旧24h selection reader，新增schema；回滚只移动后继Run的对应pointer，不热换在途Run、不覆盖历史选择。**状态：**24h基础已有；新选择集未实现/验证。

family/stage/conditioning也是资格身份的一部分：CPI经验不能靠共同“宏观”标签自动准入FOMC，事前目标不能借用post_release结果。共同事实、特征实现和经验可检索，但参数共享须由具名方法显式声明并评价；family pack变化生成新binding，后继Run使用新版本，在途选择不热换。该范围归原T03/T06，不新增学习平台。

### TD-11 学习DSL能力与宣称的进化范围不一致（P1）

**事实与位置：**`A/research_learning_packages.py::validate_supported_workflow_layout:10–42`只允许spot_evidence/features/hypothesis三节点，主要可改spot_evidence literal输入。已有learning queue、trial、use/consumption及W7历史局部证据，不证明任意新节点或当前正常完整学习链。

**用户影响与根因：**反思写出“以后检查OI变化”却没有历史OI采集/执行节点，下一次仍做不了；下载或读取经验容易冒充行为改变。模型候选表达范围与真正执行器能力未逐类对应。

**修复边界：**首条经验在已支持literal修改内真实改变一次合法采集，再由后继Run实际引用。新检索/因果/上下文/模型节点需要ComponentChangeProposal与具名开发任务，不能靠SKILL文字自动增加能力。运行错误与金融错误分别归因。**依赖/归属：**T06，TD-06/08/10；08唯一学习规范。

**直接验收：**同一缺证据问题产生非seed候选，下次执行确实改变查询、取得证据或正确缺口，并进入机制/候选；无新节点能力时明确拒绝。consumed只证明使用，金融改进另对照。**迁移/回滚：**候选不可变、trial受限、旧parent可读；回退未来selection/pointer，不删失败单位或改原结果。**状态：**历史局部，当前正常全链和扩展类型未验证。

### TD-12 当前建议缺统一适用性/冲突投影（P1）

**事实与位置：**`UI/ActionPlanPanel.tsx`、EventPrevisionPanel、EventLifecyclePanel为独立读取入口；`packages/query_views/decision_product.py:70–74`只允许spot scope与旧期限。当前04规划的DecisionUiCurrentViewV3尚未实现。多个页面存在本身不是bug，缺少统一主建议适用性才是本项。

**用户影响与根因：**较新的事件预案可能盖过仍有效Action；或已被反证的旧建议继续占首位；切换到空头账户后仍显示现货多头分支。来源时间、业务有效性和账户适用性没有单一确定性读取规则。

**修复边界：**03/04当前视图只读已持久化facts/heads/conflicts，按instrument、venue、account/risk snapshot、target、horizon过滤，再按发布/冲突规则选主项；GET不启动研究，UI不自判机制冲突。未知仓位展示各分支与限制；paper账户和用户声明账户具有不同身份。settings_changed使旧比较stale并阻止新增暴露，不撤销已触发episode的保护监控和退出责任。**依赖/归属：**T07＋T05冲突事实＋T04发布，TD-13/15。

**直接验收：**有效Action＋更新事件预案＋真实反证能按规则变更主项；现货旧long不得填perp short空缺，4h缺项不得拿24h补；旧版仍能读回。**迁移/回滚：**新view并行旧detail接口；关闭聚合首页不改head或冲突事实；客户端版本不支持时明确提示，不能默认wait。**状态：**已设计，未实现/验证。

### TD-13 现货long合同无法表达双向建议（P0）

**事实与位置：**`contracts/schemas/decision_product_v1.schema.yaml:1097–1113`、`D/action_policy.py:257`只支持enter/reduce/exit_long、hold、wait及flat/long/unknown；`UI/actionPresentation.ts:3`及ActionPlanPanel:21同义。BTC perp研究目录不能证明short建议、short仓位管理已经实现。

**用户影响与根因：**新增明确需求“多空双向事前建议”会被旧schema拒绝，或被迫退化成看跌却只能等待/卖出现货。动作方向、仓位状态与市场类型在现货设计中被隐含合并。

**修复边界：**新`decision_product_v2.schema.yaml`的ActionCandidateV2用`action=open/add/reduce/close/conditional/no_change`与`target_side=flat/long/short`；不扩写v1语义。InstrumentContractV1、AccountSnapshotV2、PositionContextV2、UtilityPolicyV2及设置revision同绑。建议首版OKX BTC/ETH USDT线性永续、单向净仓；反向先平再准入。保留独立现货。**依赖/归属：**T03/T04/T05/T07/T08；TD-08/12/14；F33追加、不替代F15。

**直接验收：**flat可比较long/short/no新增风险，已有short可减/平/持有；未知账户不能编数量；复核candidate hash、monitor版本、UI合同一致。只改提示词或标签失败。**迁移/回滚：**v1读回不变，新scope/profile显式准入；不将旧sell解释为空头开仓；退回旧版本前停止新perp意向并处理在途保护。**状态：**已设计，未实现/验证。

**执行工具同属迁移：**`tools/acceptance/validate_market_risk_plan.py:14,33–34`固定旧目录与spot，`tools/context/build_task_context.py:28–35`固定contracts.v1/ADR-0001并排除DSH/Pi内部；旧工具会误拒本次授权范围内的v2/perp/runtime改动。按05在获准首切片中修改原工具读取唯一当前`execution-contract.json`的合同版本、真实refs和增量paths，旧机器状态仅保留历史。直接门为旧合同仍可核查、新合同明确分派、缺批准引用拒绝启动；不把更新设计文档当自动批准，也不建立另一套当前目标。

### TD-14 永续短仓报价/成本/纸面风险缺专用实现（P0）

**事实与位置：**`ports/action_quote.py:30–32,219`只接受spot_scope/SPOT；`D/action_paper_accounting.py:22–26`只有两个spot scope，Account数量非负，`size_entry:134`要求多头止损低于ask，`sell:193`限制不超过持有量；`A/action_execution.py:174`还原spot_scope。现有会计没有宣称处理永续保证金，不能通过传负数量绕过。

**用户影响与根因：**有正确看跌方向也可能无法给可执行纸面方案；若复用现货收益，会遗漏资金费/强平和空头报价方向，净盈利标签失真。品种特有风险被埋在现货算术和scope parser里。

**修复边界：**03拟`perpetual_accounting`纯计算层，接独立InstrumentContract、资金费、mark/index、盘口、保证金模式/杠杆/维持保证金与强平规则版本。卖出开空用bid、买入平空用ask；费用/资金费符号与结算时点独立。研究允许缺口，纸面执行/净收益资格不允许伪造缺项。**依赖/归属：**T03来源＋T04计算/协议＋T05监控＋T08直接场景，TD-08/13。

**直接验收：**一条short获利路径、一条short止损路径、一条跨资金费结算/强平或缺mark路径；验证gross/net分离、资金费符号、保证金与不可评价原因。无需真实下单授权。**迁移/回滚：**perp独立账本协议与episode，旧spot记录不迁移解释；撤回新准入仍完成已有episode保护/结算，无法可靠处理时冻结并保留未结算原因，不删仓伪平。**状态：**未实现/验证；第一纸面切片开放前必解。

### TD-15 Run、发布、派送与用户可见仍可能被混为完成（P1）

**事实与位置：**`apps/hub_worker/research.py:1587–1589`先_record_completed再_publish_actions_safely；`A/action_research_integration.py:542`已有reconcile_missed_hooks。UI ActionPlanPanel:134明确display/ack不代表成交。独立事务与补偿本身合理，不能误写成需要一大事务；待补的是跨层公开状态与恢复证明。

**用户影响与根因：**研究completed可能还没有Action，通知sent可能用户尚未看到；若界面只给一个成功标记会误导，也会促使用户重复发起研究。

**修复边界：**03按报告/Action publication pending/published/blocked/failed独立投影，保留原hook identity幂等；outbox/provider accepted/inbox available/display/ack分开，重复派送用dedupe key处理。重放原发布不重做模型。**依赖/归属：**T02/T05/T07/T08，TD-01/07/12。

**直接验收：**Run提交后杀进程，恢复只补一次Action/outbox；再在发送后回执前中断，不能重复展示或声称用户已看；离线PC显示unobserved而非虚假达标。**迁移/回滚：**新投影可回退，业务不可变原件、hook失败与通知重试记录保留；不把旧sent记录补成display。**状态：**已有补偿与历史局部门；当前整链未验证。

### TD-16 事实告警/迟到建议与事前机会分母未统一交代（P1）

**事实与位置：**01 §1A.4核到risk alert明确`alarm_kind=fact_change/prediction_hit=false`，`apps/hub_worker/research.py:1589`在终态后发布Action；`D/action_research_policy.py`已有固定target。本轮02将普通市场改为publication_bound、事件目标仍按预登记窗口；任一目标的数学评分都不能自动证明此前风险已覆盖，也不能把错过的机会排除。

**用户影响与根因：**系统事后解释正确，却让用户误以为提前预测；只统计成功发出的方案会掩盖等待、超时和未形成建议。事件时点、候选cutoff、实际发布/展示、评分起点与原机会登记缺少同一产品读法。

**修复边界：**沿原机会登记记录全部候选/无建议/迟到/失效/等待，单列发布提前量、首次可见等待、漏报；固定目标结果与服务时效两账关联。快监控执行已发布条件，深研更新后继版，不能事后回填published。**依赖/归属：**T03/T04/T05/T07/T08，02评价与TD-15时间回执。

**直接验收：**同一事件包括准时建议、迟到建议、失败无建议、用户离线四例；全分母不漏，迟到不能算事前命中，离线展示延迟不混入在线SLA。**迁移/回滚：**新协议追加版本，不移动旧窗口/删除旧失败；旧缺display/known时间保持unknown。**状态：**已有相关记录；新全分母与时效投影未验证。

多事件与多阶段分母也按原occurrence/stage/目标登记；漏掉FOMC发布会或重叠就业事件不能因CPI主卡已成功而消失。预案、后继阶段修订、迟到实际值和结果沿同一agenda/binding引用解释，stage更名/pack升级不重置历史失败。对应03 §10.7与11完整链，归原T03–T08。

### 2.1 review-5交付与运行缺口归属（不增债项）

以下直接门补入原16项的相关关闭证据；数值及行为以03 §10.9–10.11的**单owner本机工程提案**为准，当前均未实测，不形成第二执行队列。身份与恢复缺口在相关能力开放前解决；7日运行统计在交付后有固定终点，不阻止已验证的受限能力先交付。

| 现有债项/任务 | 当前证据与剩余缺口 | 关闭时必须补的直接证据 |
|---|---|---|
| TD-01/07/16；T02/T03/T05 | `P/db.py::utcnow/as_utc`有UTC归一化，未证明本机校时/休眠恢复；03原先只有业务时点与局部时延 | UTC/IANA展示、时钟偏移/回拨反例不放行时点敏感新行为；当前页/受理时延、启用分钟分母、依赖失败与不可观测数；长期可用率独立待观察 |
| TD-08/14；T03/T05 | `pilot_runtime/readiness.py:198–221`主要核来源配置/市场flag；quote port现有10s校验仍为spot；来源在线不证明某用途覆盖 | 每用途的age/max_age、缺bar/乱序/修订和失权负例，OKX断流仅降受影响用途；不补造事实/fill，保护未完成可见；paper算术沿02 |
| TD-03/12；T02/T07 | `apps/hub_api/main.py:492–497`接收owner标签；`local_owner_session.py:58`签名会话仅harness路径，launcher仍有固定本地服务key | 本机业务principal/服务凭据分离，伪造/过期/跨owner访问拒绝且无写；secret不出现在普通证据，配置清单可复现，账户/资料/备份访问受控 |
| TD-01/15；T02/T08 | `main.py:730–751`有live/ready/pilot层次，`run-product.ps1:832,902`允许来源/Host Optional；原“ready”不能证明用户能力 | 同一build按阅读/研究/保护/paper/通知/学习导出能力与原因；Host或来源失败时阅读可用且相关新行为明确不准入，真实依赖证据不被本地健康替代 |
| TD-02/03/15；T08 | `Database.initialize:1731–1738`启动升head，历史runbook有单库备份；本次Hub/checkpoint/archive/DSH集合恢复未证 | 单owner迁移、旧对象兼容、一次隔离一致恢复/回滚证明；schema/原件hash、RPO/RTO实际值、恢复点后未决对象与外部回执核对；不重复Provider/通知/成交 |
| TD-07/15/16；T08 | 有官方启停/Supervisor与历史长日志，未形成当前候选的持续使用交接证据 | 有界manifest/启停/故障处置/备份恢复/责任与限制交接；7日观察ID、启用窗口、终点和报告归属明确，缺样本insufficient，不重复构建或全仓测试 |

## 3. 最小交付与更新纪律

07 §8.1的切片对应05的D1/D2/D3及原T任务：先使一条真实研究可交付，再一个事件/合约/目标的双向事前建议，再完成其纸面与变化闭环，随后覆盖BTC/ETH、4h/24h/72h、核心事件族/阶段、02加密原生/扩展事件入口和真实经验复用；05 D4保留原资产/模型扩展。建议可以先于完整纸面切片可见；其缺项和资格必须如实表达。不得用早期切片结清F33全部能力，亦不得等全仓纯化完才让用户看到第一条建议。

债项更新只追加证据及明确子范围：记录修改的合同/owner、实际用户结果、直接失败/成功回执、迁移回滚和未证实项。完成某文件搬迁、增加enum、写出设计、测试文件存在、旧release局部门，都不能单独把“已验证”设为是。技术债并不代表已有真实性/权限/审计控制都应删除；优先删除重复责任与隐含耦合，保留可检验的保护条件。

### D1/BTC06 实测补充：重复事件日历认证与整Task截止（未解决）

- 用户影响：真实研究9轮模型返回后仍未形成报告/Action，原3600秒Task截止失败；不能交付。当前6次真实失败，不因候选号变化清零。
- 事实：实际callback-owner22064在原件准备中执行parse_fred_cpi_calendar，经先前技能步骤read_gateway/_deadline再进入完整prepared/event认证；model绑定、input与finish收据也进入完整认证。单栈不能证明全部耗时归因；API一次采样无匹配认证帧。
- 证据：D1/BTC-06/runtime-phase-timings.json、execute-step-owner-stack-metadata.json、terminal-cause-metadata.json、terminal/gate.json、pc-failure.jpg。
- 关闭条件：具体重复解析直接反例通过，原bytes/hash/PIT/权限与依赖失效仍正确，再真实同Run审核/报告/Action/PC成功；缓存或构建通过不能关闭此项。D2/D3仍未完成。
