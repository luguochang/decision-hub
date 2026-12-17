# review-5实施记录

计划：05_IMPLEMENTATION_PLAN.md。当前任务与状态只在execution-contract.json维护；本文保留短结论和证据，详细输出放对应artifact。实际token无可用统计源时为unknown。

## 2026-10-18 12:50 Asia/Shanghai：D1受理与基线

- 用户明确结束暂停，批准review-5及OKX永续建议/纸面验证；目标工具返回active。
- 当前工作区HEAD为`1f5a31da0da012c628737e5fa3bf8a3d04b344f1`，切到`codex/decision-product-core-20261018`，保留全部历史未提交修改。
- Ruling：沿用包含R33候选的现有工作区及新分支，以当前任务路径hash登记差异；新建干净worktree会遗漏未提交候选和设计。禁止重置、clean及把其他会话改动批量提交。风险：共享工作区需在副作用前核本任务输入身份。
- Ruling：按用户批准的05/12使用本目录合同+本记录，避免另建一套skill任务状态；技能的测试先行、证据签收和最终独立审查保留。按批准影响面执行验证，不每次全仓重跑。
- 已读R33计划/局部门记录；已有R33修复不是本轮新产出。初始8047/3097/8037/8038未查到监听，正式构建/启动尚未执行。
- 下一步：两个只读子任务核R33输入及正常提交/验收入口；主任务更新旧控制工具最小适配，然后一次构建/启动及新BTC研究。当前用户结果尚未恢复，D1未通过。

## D1控制工具接线与构建开始
- 旧validator增加显式当前合同/输出位置；context工具从同一合同生成路径、合同和直接门。6个直接用例先因缺能力失败，修改后6 passed；Ruff通过；两个真实CLI执行成功。该结果只签元数据，不签产品。
- 只读审查核R33五个生产文件、七个测试与脚手架SHA匹配原记录，复用既有窄门。source-baseline.json保存本轮精确输入。
- 下一动作：R33首次正式构建；不修改或重放R32原件。

## D1首次正式构建通过
- R33 build exit=0，前端/Host各1次通过；14分31秒，未重复构建，model_submissions=0。build-execution.json显示source_count=47504，准备成本显著，记录为TD-02后续相关切片的测量依据，不为此扩大当前重构。
- 证据：artifacts/decision-product-v1/core-main-flow-20261015/release33/build-end.json；artifacts/decision-product-v1/w5w6-release-33/build-execution.json。validated receipt SHA=1817d90d2b8438021d83528ed3ea8db4d135d405934136a7e25ac470b3a27464。
- 下一动作：同候选首次启动。D1真实研究/审核/报告/行动/PC仍未签收。

## D1启动前路径比较缺陷及正式入口
- 旧start-normal33在launch marker前以release33_frozen_build_binding_invalid拒绝；已定位build-end用Windows反斜杠而读方以正斜杠作字面比较。构建/回执/脚本SHA未变。
- canonical-launch-binding.json全部11项通过，保留原失败，不改build-end、不重构建。Ruling：按已批准03正式run-product入口加载同一validated receipt，保持所有生产认证/版本guard；当前D1 live-launch-start.json独占记录唯一实际启动。风险：旧三tick脚本不能直接读取新启动记录，改查正式Supervisor/status和端口身份。
- 当前等待真实就绪，尚未提交BTC。

## D1共享数据库争用阻断（13:26）
- API/DSH已就绪；研究与优先研究generation0在组件注册BEGIN IMMEDIATE抛database is locked，Supervisor各重启1次；实际heartbeat仍旧，未提交BTC。
- 同窗口realtime多个写路径也报告SQLITE_BUSY，锁持有者尚未证明。组件register对已有相同不可变版本仍先争写锁是已证缺陷；窄修复先只读核同一manifest，缺失仍原写锁+重查，保持冲突拒绝。
- 记录首败而非通过；当前做真实SQLite竞争回归，扩展合同仅到registry及直接测试，不扩大全局timeout、不重放生产请求。

## D1两处直接修复合并，candidate-02冻结
- registry真实SQLite竞争用例先2 failed/3 passed，修复后5 passed；关联父版本/CAS两门2 passed。已存在版本只读认证，缺失仍写锁内重查，内容冲突继续拒绝。
- PC queued+failed/cancelled的旧研究错误锁住更新按钮；两个终态用例先红，修复后同文件27 passed。pending/claiming/running仍禁重复操作，保留原command和跨资产回读。
- 第一次自动Run run_f64c167e243e4807a1a83ac0be8604a9以research_skill_preparation_failed结束，原因为original_preparation_source_changed；准备期间存在候选源文件修改，故该次不能作为固定候选的有效原生效果门，不掩盖失败。改为服务停机期间冻结源码，模型验收期间禁止编辑。
- 正式stop-product exit0，保留全部数据/日志。startup-failure-01和stacks-0531保存角色首败与调用栈；全局锁持有者尚未证明，不宣称全局争用已消除。
- candidate-02只合并这两处修复，使用同一official build-product及R33已认证原件，不改原回执或认证guard；本轮改源码后的一次必要构建。新用户结果尚未通过。

## D2接续只读核对（构建期间，不改生产源码）
- 发现05里首条写BTC24h而04 U01为BTC永续4h；按用户PC首屏合同统一为BTC-USDT-SWAP/4h，后续仍覆盖24h/72h和ETH，未改总范围。
- 已核RiskExposure只有浏览器useState；设置revision、永续会计/比较、V2金融schema、新query/paper登记均尚未实现，不能用当前spot DTO换标签宣称完成。
- 第一条D2只按持久设置→冻结单位名义多空比较→同版本PC→真实纸面登记推进，再接真实报价/成交和两资产三期限。已有ActionPublication与owner回执模式复用；旧10000现货余额、enter_long与现货纸面会计不充当永续能力。D1成功前不实施该接续。

### 两处修复的直接验证命令（复用本次已完成证据，不重复运行）
- `.venv/Scripts/python.exe -m pytest tests/market_risk/test_component_registration_contention.py -q --tb=short`：先2 failed/3 passed；修改后5 passed，3.07s。
- `.venv/Scripts/python.exe -m pytest tests/market_risk/test_market_case_components.py::test_component_no_reader_backdate_and_contract_break_are_closed tests/market_risk/test_market_case_components.py::test_independent_component_cas_rollback_audits_and_fresh_original_recheck -q --tb=short`：2 passed，15.78s；registry两文件Ruff F/I通过。
- `pnpm --dir apps/decision-desk test src/product/RiskResearch.test.tsx`：queued+failed/cancelled两例先红；修改后27 passed，4.60s。同文件旧owner-command边界用例同步现行DTO，保留跨资产回读断言。
- candidate-02-build-start.json登记4个输入文件SHA；构建/原生验收之间维持固定源码。`candidate-02-preparation-stack.txt`实测官方构建在认证既有recipe archive，记录成本而不扩当前修复范围。

## candidate-02正式构建通过并启动（13:52）
- build exit0；UI/Host各1次、exit0。05:36:47—05:51:33UTC，共14分46秒；复用R33原件，保留原回执。四个修复输入SHA仍一致。
- 官方run-product首次加载candidate-02，Supervisor PID=4512，模型gpt-6.1-sol；发布回执SHA=5a176d69862051fc34e0d2af03234728924453db35714986331dcc18d8e0ffd4。当前等待业务heartbeat，启动不等于D1通过。


- Chrome在candidate-02 API就绪后重新加载，旧owner请求仍显示执行失败；更新当前资产研究按钮isEnabled=true，实机确认永久禁用已解除。当前仅签按钮恢复，尚未点击新命令，等研究新heartbeat。


## candidate-02 Chrome BTC首次真实请求
- 研究/优先研究新heartbeat均在线且无错误；本候选两个角色restart_count=0。启动警告不当最终readiness证明，实际以新心跳核定。
- Chrome点击更新一次；command=f5249b11-8e3c-4991-b233-3275982ce42c，request=riskresearch_55b2fcccdaf1155a224fe45591a85277bd081815；owner API回读身份一致。
- 首次准入生成run_a560aa3cbf7c45c18bf66cdd74a8890b，06:06:51UTC进入running。保留同一请求，不替换成较新自动请求，不重复点击。
- artifacts/decision-product-core-20261018/D1/BTC-01/command.json、owner-initial.json、owner-current.json、observations.jsonl及pc-request-accepted.jpg保存实际证据。已从原请求打开对应PC执行页；模型/审核/同Run报告及Action尚待结果。

## BTC-01进入原生端及证据工具异常
- manual请求实际由priority Worker（local-product-research-priority，真实Python27088）承接；主research20972的idle栈不能解释本Run等待。只读审查排除priority与后台usage共享HeavyWorkAdmission。
- Link回执确认accepted_at=06:11:44UTC，进入running；skill selection和baseline plan已有保存原件。Host prompt读取经历约14秒/次，API/priority调用栈已存BTC-01；不能把Heartbeat/Run更新时间当新分析。
- 原生trace首个工具在06:14:52返回spot_research_original_stale；Run仍running、非整体终态。当前核精确原件时间/新鲜度判据和合法补充路径，不能以增大全局timeout或伪造新时间消掉错误。
- 当前候选源码持续冻结；没有重启或重复提交。D1未通过，模型/独立复核/同Run报告与Action待真实结果。

### spot_research_original_stale时点核对
- 只读核实：工具按实际started读取当前已提交ledger，不固定使用06:06请求初始行情。失败06:14:52时可见最新分钟收盘06:11:00、known06:11:54，close距started约232秒，超过现行180秒门。
- 对应06:12采集于06:13:22报market_path_transport_unavailable；06:15/06:17采集已成功。故不能认定“准备过长导致冻结材料永久失效”，也不能放宽新鲜度或伪造received时间。
- 已有合法恢复：同资产/原窗口/原预算内由native新工具call产生新request_id读更新ledger；旧失败保留。server baseline失败与loaded后首个native匹配失败必须区分，后者不能用后续成功覆盖selected skill的首尝试证明。当前只观察实际恢复/终态，未修改代码。

### 基线来源恢复已有真实进展（14:19）
- 06:14:52失败request_id精确匹配research_baseline_plan:1 hard slot0；是server baseline采集，不是native emission，不占selected skill首次匹配尝试。
- 备用market.crypto_derivatives从06:16:58执行至06:17:28成功，已保存真实工具原件。当前仍在首Provider之前的基线准备，不能宣称模型已分析或已有建议。
- backend-wait-observation-0619.json记录精确时间、采集间隙和原件关联。源码未变、未重启、未重提；继续同Run至真实可用结果或明确终态。

## BTC-01终态失败及精确修复切口（14:30）
- Run以research_provider_native_context_invalid失败。terminal/gate.json：owner身份、真实证据/工具通过；合成、独立审核、报告、技能实际消费、同Run Action均未通过；D1=false。
- native-context-failure.json保存本地提交guard原件：真实首次受保护上下文首段1500bytes，校验器因baseline含spot_research_original_stale要求2302bytes；makeClaimedRootContextMessage绕过共用introduction，漏802bytes恢复说明。两路独立代码审查一致。
- 初始native真实prefix0..5、step6、prompt7、snapshot10均满足已有顺序门；排除把非空prefix当本次根因。没有Provider request_started，不能称远端模型400或DSH SDK不可用。
- 修复只统一首次claimed上下文与后续校验的说明生成函数，保持全部身份/证据/时点/前缀门；先以stale+真实非空prefix的构造→验证测试重现。产品已正式停止后才允许编辑；原失败和用户回执保留。

## D1-NATIVE-CONTEXT直接回归与独立签读
- `pnpm --dir extensions/dsh/decision-hub test tests/retained-context-baseline.spec.ts`：RED为stale合法路径1 failed，no-stale与5个篡改控制6 passed；GREEN为7 passed，3.91s。git diff --check通过。
- 用例经真实本机HTTP/readResearchBaseline的认证WeakSet，再以原生形态0..5前缀→step6/prompt7/snapshot10→真实verify；不是mock掉认证器。未覆盖真实SDK调度/生产baseline/完整Provider，交下一次真实Run门验证。
- 生产只统一introduction，preappend显式跳过尚不存在的completion计算；完整认证/身份/时点/内容/大小门保留。独立静态审查两文件无阻断，未重复已过7项测试。
- candidate-03-build-start.json冻结6个输入SHA。开始源码变更后的一次正式构建；相同blocker失败次数仍为1，不以candidate编号清零。D1正常成功仍未取得。

## T01已有自动化边界核对
- tools/dsh_native_acceptance.py:151及:452：ScenarioRuntime成功场景使用官方Web Session/Loop/Tool/JSONL，但关闭LLM/sources/market，worker为replay/replay.research；replay.patch.yml关闭真实model transport。
- 该场景不得为当前live prepared、selected-skill、真实SDK model options及Provider transport签收。本轮未为不覆盖当前边界而重跑原replay，也没有把预制回复合并算live成功。
- 新7项只覆盖本地retained-context构造/校验合同；managed live实际准入、SDK真实拼接、selected技能实际消费、Provider input/delegate/transport留给candidate-03有限真实验收。T01仍in_progress，不能标整项完成。

## candidate-03构建通过与正式启动（15:04）
- 06:48:07—07:03:43UTC，15分36秒；UI/Host各1次、exit0，整体exit0。六个输入文件SHA仍匹配。
- 官方run-product首次加载新回执，Supervisor PID=18588，receipt SHA=8f6396be3dba2ede3644cf0e117ecb60e54edd9870d6e2de576ff0ad3103417f。源码保持冻结，后续必须取得真实Provider和完整同Run成功证据；相同blocker失败次数仍1。


## candidate-03新心跳与Chrome BTC-02受理（15:14）
- 十个官方受管进程均running、restart_count=0；研究和优先研究新heartbeat为07:13:39UTC、last_error=null。
- Chrome旧失败原回执仍可读、更新按钮可用；点击一次保存command=c80a8bc7-9c9e-40b0-85c4-c40e67e4160b，request=riskresearch_22421a02c38c521a63f38b3ce0ea93e8dba6bd70。owner API确认同身份，当前pending_admission、attempts=0，尚无Run。
- 本次BTC-02绑定candidate-03/8f6396be回执；保持代码冻结、不重提、不换自动请求。后续须真实Provider、审核、同Run报告/Action与PC回读，当前没有完成D1。

### BTC-02原生准备和基线推进
- 原请求准入为run_43473759b45b48eb91627270fb8082c6，priority owner实际Python25704；native session=dsh_f8c80dfc3754c1c7fe69a3d545da0c282b9d8ea0ab127ac7854c7a795fabb6a1，07:19:57UTC受理。
- 单次实际owner栈显示运行绑定/graph原件认证，未见SQLite等待；不是用主研究idle栈解释priority研究。
- 07:23:29 spot_market_facts成功；07:28:17 data.historical成功；只读观察累计3项baseline成功、无失败。当前尚未Provider首请求，不能称模型或native guard已通过。证据BTC-02/runtime-current.json；Chrome已从原回执打开对应执行页，并按需读取一次材料快照。

### BTC-02真实native上下文门通过，等待transport
- 第4项market.cross_asset因20s capability_deadline传输超时失败；第5项market.crypto_derivatives成功，基线累计4成功/1失败，失败原件保留。
- 07:35:47 receipt_started→07:36:29 receipt_completed，dispatch=4eccfc86-7029-4b1e-a25a-a1ccc8c66458，实际input335978bytes，run/session hash与BTC-02精确一致。真实verifyRetainedRootContext位于prepareProviderInput之前，故实际原生提交前guard已通过；尚无delegate/request_started，不能说模型请求已完成。原件provider-first-boundary.json。
- PC按需重读已回显4材料/3工具，截图pc-evidence-progress.jpg；读取是快照非自动材料轮询。
- PC临时2/3来自analytical_assessments 90s超时，07:37:26该渠道recovered，07:37:29 realtime及API/研究/优先研究心跳均last_error=null，无干预恢复；实际证据另存。没有据此重启或扩大超时。

### BTC-02首个真实Provider往返通过（15:41）
- 首输入后的loaded callback于07:36:29受理、07:40:17提交完成，attempt1/error=null；这约228s属本地技能证明，不是远端模型等待。保留为已测阶段延迟，不以扩大timeout代替定位。
- 同dispatch于07:40:21.831 delegate_started，07:40:22.018真实request_started，07:40:28.728 headers_received，07:40:29.387 first_sdk_chunk；input hash/Run/root/generation一致，transport=d72221db-f82f-4dad-b7f3-444ac3631b80。Provider路径确已响应，非预制回复或仅本地注册模型。
- 原生开始tool-call-chunks；当前selected/loaded各1，执行/消费、独立复核、报告/Action与PC终态尚待。D1仍未签收，不把本地guard与Provider首响应等同整链成功。

## BTC-02终态及两次失败跨层复核（15:50）
- 07:48:59UTC Run failed/dsh_turn_error；一次terminal capture：真实owner身份与材料工具通过，其余合成/技能执行消费/独立审核/报告/Action均false，D1=false。Chrome准确显示失败/报告未保存，pc-terminal-failed.jpg保存。随后官方stop-product exit0，仅停受管产品、保留数据日志。
- 精确首因：native call159于07:42:04发起，显式65s包装于07:43:09回TOOL_TIMEOUT；同call Gateway直到07:44:01才reserved、07:44:22成功，新增ev_ec9816b166fd2bd0d4d58a9c120e4854。不是远端模型失败，也不是工具实际取证失败。
- 后端accepted证据已存在，但原生只有超时错误，trustedSynthesisEvidence正确不把它当已交付；retained projection要求accepted证据有可信交付，第二pre-step因集合差集报native_context_invalid。两路独立审查一致；两次compaction虽真实完成，未证其单独损坏surface，不能误归因为压缩丢失。
- native-idle-first-cause.json SHA=dbd6b0e1b1eb3ffa8719269fe20f8517fa1482b62179d44a135bbcc0b641de21。相同D1上下文边界有效失败计2，触发有界跨层复核；禁止不经直接复现就盲建candidate04。下一修复聚焦managed后台工具的观测时钟与真实成功交付，保留证据认证门，不全局放宽timeout。

### 两路复核后的唯一修复决策
- 65s来自research-tool显式SDK注册和fetch定时；不是SDK默认。官方ToolDefinition仅静态number。Kernel能力20/60s只计真实能力执行，不能当catalog/认证/耐久回执总等待。
- 复用现有认证catalog GET，携带Method/Link一致的原绝对Task deadline并纳入catalog_hash；不新建任务平台。受管工具用同一Task剩余时间覆盖实际观测，外层不得先于该Task制造虚假TOOL_TIMEOUT；legacy/replay仍保留65s内部等待，父取消保留。
- SDK合同Task上限3600s，不扩大Kernel能力deadline，不放宽可信交付guard，不禁用压缩、不猜更大的模型上下文。采用已有长HTTP原绝对deadline传输，避免另一个hidden300s限制。
- Pythoncatalog与TS工具/官方SDK直接回归分工并行；新增许可路径已写execution-contract。先RED/GREEN：虚拟138s正常回执可交付、原生失败+后台晚成功负例仍拒；现有SDK real-loop压缩模板能有界复用才做，不扩新验收平台。完成后一次新构建/真实Run。

### Python目录期限接线完成
- research_catalog.py仅补4处：snapshot datetime字段、由已验证Method取得deadline、scope ISO返回；既有catalog_hash自然覆盖。既有Method/Link deadline一致门不变，global目录仍无scope，bound live/replay均明确deadline。
- 真实Factory测试RED 2 failed/1 passed（40.84s），GREEN 3 passed/17 deselected（36.15s）；global/legacy兼容2 passed（4.74s），Ruff F/I通过。未篡改fakeclock。root对照candidate03原件独立静态签读4处生产差异及真实测试，没有重复执行已通过门。
- source SHA=ca1e49b5b374cf75fd746538c932771f09c09bf701e50b51f1d32b98e3f809c4；test SHA=ea6f70f8c5f98878d258d6e918c6a79470b219896131a2b399c9d574f0e18ff0。TS原生期限修复/实际SDK直接门仍在处理；D1未通过。

### 官方SDK直接回归红绿及边界签收（16:10）
- 主RED16:05：官方SDK real loop/registry/timeoutpolicy产生65s native错误，两次真实compactRegion后，晚到durable证据被真实retained projection拒；正向1 failed、晚成功负控1 passed。harness复用官方built包，未改.cache/依赖配置。
- GREEN：research-managed-lifetime.spec.ts 9/9，query-catalog.spec.ts8/8，research-tool.spec.ts10/10。真实138s工具成功回执→两次compaction→第二模型input精确ev/hash；绝对期限跨catalog/POST/body不重置、已过期无POST、父取消、legacy/replay65s、晚成功负控均验证。
- 默认生产baselinePost真实localHTTP测试：虚拟310s等headers仍未失败，返回真实JSON后完成、计时器0；不再借global fetch隐藏300s。已有query-catalog测试仅同步scope.deadline_at fixture并纳入hash，不改业务断言。
- root对照candidate03原件独立签读两生产TS差异和SDK用例。SDK压缩是pre-step中两次真实compactRegion，summary为本地受控文本；未验证automatic pressure阈值或真实LLM summary，不能说整个SDK压缩机制全覆盖。当前只准备新候选，不称D1/产品完成。

### candidate-04首次构建前置未通过（未开始编译）
- 13个输入SHA已核对冻结。第一次正式build-product调用于原件保留预检报retention_selected_v3_not_registered，4秒退出；UI/Host构建次数均0，未启动模型或产品。失败目录完整保留，未覆盖原件/修改guard。
- BTC-02已使用candidate03的V3安装，旧retained registry尚无其exact installation；需要调用现成research_recipe_archive --capture-v3，以真实graph_recipe_selection+prior03 receipt/hash封存安装闭包，再把capture三参数传回build-product。该准备遗漏归发布接线，不计新的真实研究失败。
- 严格capture和最终构建命令参数将保存为可复用artifact，下一次更换源码前按同流程捕获当前实际安装，避免重复遗漏。不存在重跑已通过单元门或全面再审查。

### candidate-04b仍在编译前预检未通过
- 精确capture03单次CLI成功，419个产物SHA逐项验证；传入完整3参数后仍retention_selected_v3_not_registered，UI/Host再次均0。原candidate04/04b目录均保留。
- 当前capture只证明BTC-02安装，不能推定数据库全部V3使用记录已覆盖。已停止构建重试，触发一次完整set-difference审查：全部真实selected installation（graph+receipt+pointer）对prior03 registry+capture；须补齐所有真实缺失并证明coverage后才允许第三个fresh预检。新发现不计为真实研究/模型的第三次失败。

### 两次发布预检后的范围纠偏（root操作问题）
- 对照上次成功candidate03实际retention-preparation：selected_v3_retention_coverage=null，captured_v3_preparation=null。root重建命令时新增可选RetainedComponentCatalogDatabase，额外激活全库historical selected coverage及组件DB保留；该参数不在上次正式候选的构建范围，属于本次操作扩围。
- 完整审计为118条V3选择、75个唯一安装，对prior03+currentcapture120注册有56覆盖/19缺失（含w5w6-release13–33及candidate02等），原件selected-installation-missing-audit.json保留。没有伪称它们已认证或删除它们。
- 决策：停止19项历史捕获扩张，恢复原官方默认构建范围，移除root额外加的可选数据库审计参数；保留已经严格验证的当前03 exact installation capture。未改校验器/脚本/历史原件，当前回执/闭包/身份门继续全部执行。历史全库覆盖明确归TD-02/T08，后续单列必要范围，不充当当前原生工具修复前置。

### candidate-04c正式构建中
- current03 capture停扩围后再次独立核实419项SHA正确；13代码/测试输入仍冻结一致。按prior03实际官方默认范围调用build-product，保留current03 capture，无可选全库数据库审计。进程session88537已启动。
- `candidate-04c-build-start.json`保存完整script/parameters/input hashes，后续直接复用这份参数结构，只更换真实prior receipt/capture和fresh output，不重新凭记忆拼可选参数。
- D1 native/context失败计2仍保留；04/04b均0编译属发布参数扩围失误，不能当新金融研究结果或已通过产品门。完成构建后先新heartbeat，再Chrome一次BTC-03。

## candidate-04c构建通过并正式启动（16:43）
- 正式build 08:28:03—08:41:09UTC，13分6秒，exit0；UI/Host各1次exit0，validated receipt SHA=4c3cd88ee5aa5ef1a1ec803f76905f4b0a33c3e513d93c3cc1d19eeb1048f679，source_count48697/artifact_count44。原件保留120个archive（prior119+current03capture），selected wholeDB coverage明确null。
- 13输入SHA在启动前再次一致；08:42:57官方run-product启动Supervisor11228，全部功能开关沿candidate03，模型gpt-6.1-sol。完整参数及stdout/stderr路径记录candidate-04c-launch-start.json；后续保持源码冻结。
- 维护期间Chrome明确显示服务状态未知/连接中断/旧内容保留，未假装在线。新心跳到齐后仅从PC提交一次BTC-03，须真正完成原生工具→后继模型→独立复核→同Run报告/Action/PC，当前D1仍未通过。

## Chrome BTC-03已受理（16:54）
- 08:52:56UTC两个研究新heartbeat无错误；十个进程restart_count=0。Chrome旧失败原回执保持可读、更新按钮可用；08:53:19点击一次，command=390bdebf-15c4-49be-a35e-dd474e6a642b，request=riskresearch_e0345677eb6ea015deb79c5a498757477942ffe0。owner API确认身份，当前claiming，尚无Run。
- BTC-03/command.json与owner-initial.json、pc-request-accepted.jpg保存正式candidate04c绑定。期间不重提、不重启、不改产品源码。
- 新增artifact只读observe_run_metadata.py，复用真实SQLite索引，每30秒读该request/Run/tools/skill/model记录元数据，状态变化才追加metadata-progress.jsonl；只读连接每次关闭，最多75min或终态即停，不发请求/重试/模型。session28828负责当前BTC03；完整gate仍仅在真实终态读一次，避免反复重读材料和额外agent轮询。

- BTC-03于08:54:35只读观察已准入run_bf86f40cb7524f819506f308da3a3dd5/running，Chrome从原回执进入该执行页；当前尚无native link/model。准入不是研究成功。

### 2026-10-18 09:07 UTC — BTC-03 在途记录与验收口径预审

- 当前 Run `run_bf86f40cb7524f819506f308da3a3dd5` 仍 running；只读观察已见首个 `spot_market_facts` completed，尚无报告/完整成功结论。源码与候选04c保持冻结，不重复提交。
- 独立审查在读取本次终态之前指出：旧M5 `accepted && limitations==[]` 是完整Forecast强准入的条件，不能替代review-5 §08/5.1对有限范围发布的验收；固定三节点名也不能替代实际认证workflow要求。旧11项结果保留诊断，新增口径必须验证真实native候选/独立review/durable effect和实际同Run可用报告/行动，具名限制原样保存；不能手工放宽Hub发布门。实施仅修改只读artifact helper，不改产品。
- 利用真实运行等待时间，委托候选会计纯函数草案存于 `D2-preparation` artifact；禁止改产品、构建、测试或调用模型。该准备不表示D2启动或通过，D1正常主链成功仍为下一实施切片的前置门。

### 2026-10-18 09:19 UTC — BTC-03 首次真实 Provider 调用与独立历史进程错误

- 本Run五项基线调用均completed；第一次输入345544 bytes，09:14:32开始保存，09:15:14完成；随后09:19:05.985 delegate，09:19:06.122真实transport request_started。尚未将发出请求记为研究通过。原Task截止09:54:30.833，未续期。
- 发现 `historical-worker.0.stderr.log`：09:02:29旧datajob `datajob_b03089e05efc4c74a538653e6a3eceda`处理失败后UPDATE data_jobs本身又遇`database is locked`，进程退出，Supervisor启动generation1。本Run历史工具已completed。此为TD-02仍未闭合的独立SQLite故障；本次不清库、不重启研究、不在D1中转为全局数据库优化。

### 2026-10-18 09:24 UTC — managed tool lifetime 的首个真实正向证据

- 原生日志同session seq155 `tool/call`→seq156 `tool/result`，耗时131.533秒，`isError=false`，返回实际 `research-capability-result.v1`，含本次新证据 `ev_e190e062f93c97664fa41a8deb472956`。这证明当前SDK包装没有在旧65秒处误报失败；不是仅后端迟到completed。
- 证据 `D1/BTC-03/native-first-tool-delivery.json` SHA256 `24447283452a4686f2970e01802cb692d407ec92e551478e56e1d3b0dbaa604c`；Provider首次返回证据 `provider-first-boundary.json` SHA256 `521ef1d90ef9b4784d786569ea8a088cfa517e36887903f196cd71586408c7e0`。
- 后续受保护上下文、审核与产品发布尚未通过，不能据此宣告D1完成。

### 2026-10-18 09:37 UTC — 技能回调慢点的一次 owner 调用栈

- `execute_step`于09:30:45受理；09:36:48投影仍authenticating_originals，last_work_progress_at=null，lease owner为主research Python PID14236（不是API PID7548，也不是本Run的priority owner）。先抓API栈全idle，随后依lease定位正确owner；未使用locals。
- 正确owner栈保存 `D1/BTC-03/skill-auth-owner-stack.txt`：`research_skill_nodes.freeze_gateway_in_session:366 → PreparedOriginals.verify_after_writes:834`处逐行复核；并行续租线程阻于BEGIN IMMEDIATE。单次栈仅证明此刻在writer内验证，不能证明整个6分钟均持写锁。
- 已委托窄审读集来源/现有计时和最小保强校验修法；不在活跃候选改源码，不重复抓栈/构建/研究。该开销与真实模型研究耗时分开，若阻断终态按证据转下一修复。


### 2026-10-18 09:56 UTC — BTC-03 终态失败；下一修复限定到持锁读集批读

- Run于09:54:37 failed/provider_timeout；native seq365于09:54:30.862结束，实际错误dsh_host_read_deadline_elapsed，与原Task09:54:30.833吻合。最后features callback于09:49:36受理，09:54:30 expired/skill_callback_deadline_elapsed。不是本次Provider/SDK不可用：五次真实模型返回，131.533秒工具成功交付，新增证据经两次真实compaction后下一模型输入成功。
- 唯一终态API完整capture完成：owner/真实取证通过，其余报告、审核、方法完整采用、行动、snapshot均未通过，D1=false。PC真实显示失败/报告未保存，截图BTC-03/pc-terminal-failed.jpg。原生日志冻结副本及terminal-cause-metadata.json（SHA eb87b1c2a06b3169567a3fd75ac094eb02576fc0121dc6994450e9c989b3bde2）已保存。
- 官方stop-product exit0，源码未改。已委托只capture当前04c实际选中V3安装；不会重新审计19项历史安装，不传可选wholeDB catalog参数。capture完成前不改产品。
- 有界审查确认同一prepared外层读集两次pre query重放、三次post逐行核验，spot_evidence callback实际385.042秒。单次owner栈表明首次post扫描时持writer，续租等待；N和各阶段占比仍未测得。限定下一改动为原函数全列PK分批读，保留全部校验及三次调用，不改Task预算，不删金融/审核门。批读单元草案已准备，尚未应用或执行。
- umbrella D1有效失败计数保留并升为3；这次已有新可证伪原因和限定修复，没有把计数重置掩盖历史。ETH/D2/D3仍未验收；D2候选artifact不算已实现。


### 2026-10-18 — candidate05 单函数修复、直接验证与正式构建

- 当前04c安装已严格capture：producer仅1次exit0、416原件/419安装hash全匹配；prep SHA cc0327bc8ccb4568509eb02dab9a8a3fac000b950586846c049d842d690abd35，完整argv/参数存candidate-05-v3-capture/capture-build-reference.json。
- 新测试先复现257单行SELECT超过<=4预算（9.12s）；第一次fixture唯一role冲突已修正，不算目标RED。只替换PreparedOriginals.verify_after_writes：同model/columns按PK分批，完整字节digest、缺行/duplicate、mask、source/prechecks、no_autoflush和全部调用保留。逐行立即hash只留PK/mask/digest。
- 独立审查发现SQLAlchemy ORM默认仍缓冲整批；新增实际sqlite Cursor用例先RED（129行触发2次fetchall，9.08s），查询加yield_per=1后流式读通过。另两处测试访问closed-session ORM对象的fixture问题改为锁外冻结primitive列值，未为测试改产品语义。
- 最终20项直接/既有兼容检查passed57.97s，RuffF/I passed；未跑全仓/旧live回放。证据readset-batch-preparation/direct-checks.json。源码SHA73b85f61cdf8d375f125116eb9a0077ea39bbcf558f34156a1a8c7adc143756b，testSHAc6ba622d47c44fb0e7df2f6f475925defb255e6f6a30f8b3c4b284ab0275e8ea。SQL往返改进不证明真实锁时延或D1成功。
- 15份既有及本次source/test hash冻结。仅一次正式build正在运行session17851，精确参数candidate-05-build-start.json，沿04c默认scope，不传wholeDB可选审计。构建完成前及真实运行期间不再改产品。ETH/D2/D3仍未通过。


### 2026-10-18 10:29 UTC — candidate05 正式构建通过并启动

- 构建10:12:46.583→10:28:37.632，exit0；UI/Host各1次exit0。receipt SHA8d090c3d099ef2254d3ac4ac7305ef31e13d441fcc1f01fa27f28f9f78034341；source49893/artifacts44；pluginhash仍f5c7f0a48b7a49fa3f36531c96df0a7bd27c8db23f5e25d9d8c5eb03050b3e8b。15source/test哈希再次核对一致。没有原生/整产品完成主张。
- 按与04c一致的官方run-product参数隐藏启动，Supervisor27644，模型gpt-6.1-sol及原学习/技能/行动/回调开关保留；完整argv存candidate-05-launch-start.json。等待实际研究心跳后才在Chrome创建BTC04，不把Supervisor启动当研究ready。
- 原只读observer加入现有skill callback job状态/阶段/真实work_progress，current快照每轮更新观察时刻，JSONL仍仅记语义变化；观察时间不等于研究进展。AST解析通过，无产品源修改。四份设计文档的过期暂停状态已统一指向当前执行合同，不改功能完成状态。


### 2026-10-18 10:44 UTC — candidate05 新心跳与 BTC-04 同请求验收

- 新启动logs=20261018T103039530Z；10个受管process running/healthy、restart0、last_error=null。研究/优先研究实际started_at10:38:10/10:38:09，新heartbeat10:39:44/10:39:43，无错误；不以进程存活替代ready。
- Chrome首页保留BTC03原失败回执，所选scope已核为BTC spot，3/3在线，更新按钮enabled。仅点击一次更新；10:41:47.617719受理。command60ef5c8e-d8ae-4c5f-af59-0c334ec84dea → request riskresearch_09ac23db31a3c28c2db1436053b04f0c46e0bba4 → Run run_5139d2b6c71a4c3aab2a29b0d6e7d7cf running，原owner回执已保存于BTC-04/owner-initial.json。
- 从该回执按钮进入对应Run执行页，不换成自动最新Run。只读observer session47407，输出BTC-04/observation-current.json与metadata-progress.jsonl，含既有callback phase/work_progress；程序不提交/重试。
- 读取trigger辅助记录首次把owner-command:前缀当原UUID导致本地capture校验退出；校正实际schema前缀后只GET原command，未重复POST。该辅助错误不是产品运行失败。
- 当前源码冻结；D1/ETH/新perp/学习真实闭环仍未通过，待本Run终态后一次完整capture。

### 2026-10-18 11:04 UTC — BTC-04 基线结果与耗时复核

- 本Run spot_market_facts、data.historical 与两次 market.crypto_derivatives 均 completed/error_json=null。market.cross_asset failed，错误 research_capability_timeout/cause capability_deadline，声明 deadline_ms=20000，实际 reservation 10:58:57.612948→11:01:00.744778。该记录约123秒含周边处理，不能直接声称网络请求占满123秒或持锁123秒。
- 尚无模型完成/报告，不把取证完成当研究成功。原Task 11:42:44.094050UTC截止仍固定，未增时、重提或重启。只读observer47407继续观察原Run。
- 委托一次有界关键路径只读复核，区分网络/模型与内部原件校验开销；仅写BTC-04 artifact，不修改当前冻结产品或发起额外研究。跨资产缺失属于本轮必须披露的材料缺口，不能冒充完整宏观覆盖。

### 2026-10-18 11:17 UTC — BTC-04 首轮真实模型与关键路径结果

- 已有真实Provider request_started11:10:29.932、HTTP200/headers11:10:33.785、first_sdk_chunk11:10:34.108；只读观察11:12:10已见model_finish1。不能把早于此的receipt_started/完成误称上游已经返回。loaded callback11:06:02.939909→11:10:28.058854 completed/error=null，后续原生spot工具已完成，仍待后继模型/独立复核/发布。
- 独立有界审查critical-path-review.md（SHA b8dc0988442395db1932859dff67d4d28699f3eddf0e9bef4e2101989379b0f2）量出基线三段无已准入工具的间隙合计373.361秒。第一处model-binding的RO original_auth27.486秒，writer_wait0.0368秒、writer_lifetime1.065秒、post rows0.311秒。当前批读修正只覆盖post，不证明整个认证已快。
- 下一候选仅准备artifact级同步admission隔离切口及取消/Session同线程反例，不在活跃源码应用。同步阻塞事件循环是符合时序的假设，尚非已测因果；不放宽原件、权限、Task或20/60秒数据采集限制。
- D2共享合同/设置/会计均仍未应用；公开OKX instruments探测两项200/code0且ctMult原值为1，元数据缺交易所规则真实生效时间。新增来源候选保留unknown/null，不能用listTime/采集时间替生效时间或把缺paper条件当作整个研究禁用理由。

### 2026-10-18 11:33 UTC — BTC-04 独立响应反例和真实 callback 热点

- 临时SQLite上的真实Gateway execute路径单case已得到干净预期RED：1 failed in6.48s（含启动8.375s），仅失败于独立async timer不能在同步auth退出前运行；真实reservation completed、offline adapter一次。首次测试network guard误拦Windows loopback self-pipe的teardown错误保留，夹具修正后仅同case再跑一次，无生产代码修改。命令和hash见admission-preparation/red-execution.json；不据此虚称量出了V3全部耗时或取消修复已通过。
- 当前原生session seq190于11:25:45.825记录TRANSPORT/Connection error，SDK按原策略自动retry1/max2；不是root重提Run。后继model_input4/model_finish4已见，但finish计数包括失败记录，不能当作四次成功分析。
- execute_step callback11:29:32.799968受理。只读查其真实lease_owner=skill-callback:23080:...，11:32:27仅抓一次无locals栈并保存execute-callback-owner-stack.txt。此刻active+GIL处在CPI历史chart解析，经event-owned scenario、bundle、prepared execution、loaded skill/workflow回到prepare_originals的operation阶段；此栈不是writer post或DB锁等待，也不能证明整个callback都在该函数。
- 新窄审callback-preparation-review.md证明每row/SQLite progress的request_check会重复DB fence及请求hash/JSON，实际次数未知。现有event_read_scope已提供physical RO snapshot内完整原件复用，但skill scope未启用，默认archive实例身份也需核对。下一候选优先评估复用既有scope、分开便宜abort checkpoint与必要完整fence，不删来源字节/范围/权限/写入复核、不改金融算法。

### 2026-10-18 11:46 UTC — BTC-04终态未过，停止同输入重试并实施已定位修复

- 原生seq35611:42:44.104返回skill_callback_commit_unconfirmed；seq35811:42:44.128结束dsh_host_read_deadline_elapsed，与原Task11:42:44.094050一致。Run11:42:50.573257 failed/provider_timeout为聚合错误，不能宣称Provider/SDK不可用。后续execute_step因deadline expired，无报告或同Run行动。
- 唯一终态capture exit1，owner/真实取证通过、其余核心报告/审核/完整技能消费/行动/snapshot未过，D1=false。Chrome原任务真实显示失败/报告未保存、可查看原因与恢复，没有点击重试；pc-terminal-failed.jpg已保存。原生日志封存SHA5013e0fe27b7ea66b1bf165510ae1a9a0461feb9ceed0abe0304d206b943dc8b；terminal-cause-metadata.json SHAceb70ed3285d038fe66eac239ac66fa997a0438232cb18e3c38c60a440c322c3。
- 官方stop-product exit0，数据/日志保留；只读observer47407终态自动exit0，不再轮询。有效D1失败累计4，未重置或把post单元通过当整链成功。ETH/D2/D3未验收。
- current05真实V3安装严格capture producer仅1次exit0，417原件/420安装source全SHA匹配，prep SHA8ab882bf196a913f6034d5a9fc29734c991dc9206807bc8853a53e42d5372154。完整下一build三参数在candidate-06-v3-capture/capture-build-reference.json；无wholeDB可选参数。完成后才允许源修改。
- 下一一致性准备修复仅分两独立源集：Gateway/observability同步准入与取消归属；skill/callback/event physical RO快照复用与checkpoint分离。实际source/test范围、失败4和证据已更新execution-contract。正式构建前先定向证明具体反例及guard保留，不再同一代码盲跑完整60分钟。
- 操作复盘：给已完成子agent的send_message只投递消息，不触发新turn；新工作必须followup_task。此前追加event-scope意见未被触发，已纠正并开始实际TDD修复，避免把子agent静默误认为持续审查。

### 2026-10-18 12:11 UTC — 两项实际修复与固定候选

- Gateway/observability两源完成：整个同步准入与预留在一个worker线程内创建/关闭Session，不复制父ContextVar或Windows句柄；adapter及daily/return/capture仍在原loop。自身COMMIT完成后才授予六字段清理归属；取消/截止/提交后异常精确取消自己的预留并同事务审计，旧幂等行无该归属，预算不返还。
- 主直接门12passed/58.69s；静态审查发现已提交原件缺失不能报清理成功，以及COMMIT后tool_started日志异常漏清理，两项均真实RED后修复，最终仅两用例2passed/19.09s，保留原异常、adapter0与exact own取消。不为这两处改动重跑整个门。命令/前后SHA见BTC-04/admission-preparation/applied-checks.json。
- callback/service/event scope三源完成：复用已有native事件读取，仅在skill的同一physical RO snapshot内缓存完整情景，接收既有_LocalOriginalRead边界而非caller bool，不在SELECT-only阶段发PRAGMA；每hit保留archive原字节/hash和caller cutoff，跨snapshot/不同root/自定义archive不复用。只读checkpoint改为既有stop/lease-watch，入口/准备后完整检查及真实writer全部fence仍在。
- 该组先4failed/6passed，最终11passed/33.07s；新增业务行1/33加夹具原行后，实际捕获读集2/34，完整jobs.check从12/76变2/2。此为机制证明，不是434.23s实际callback改善证明。取消的RO感知沿既有renew/last-confirmed界限，未承诺DB阻塞时的固定20s感知；writer仍必须新鲜拒绝已取消任务。命令/限制见BTC-04/callback-applied-checks.json。
- root独立审查5源；Ruff F仅发现callbacks旧unused encoded import，移除后7文件全过，未为无行为改动追加单元测试。agent原SHA/测试记录保留，清理后最终SHA和审查见candidate-06-root-review.json。22份已有与新source/test再次核实冻结，candidate06正式构建开始，未签D1/D2/D3。

### 2026-10-18 12:32 UTC — 构建执行中断的复核与持久跟踪

- goal续接后旧tool handle75468已不存在。两次精确OS检查确认build-candidate06/build-product/prepare-product-retention等对应进程均无；candidate06仅有source inventory和部分retention，未有build-execution或成功receipt，也未到必先生成后才能UI/Host编译的后续产物。判为执行中断、退出原因未知，不能报成功或当正常构建拒绝；未新增真实研究失败。
- 旧candidate06目录/22输入/严格capture06均保留，不删除、不重做capture、不改产品源。以fresh candidate06b输出重启同一官方build参数；不添加可选全库catalogDB。新wrapper用隐藏Start-Process，落盘PID/启动时刻/stdout/stderr/最终exit JSON，避免仅依赖跨turn短生命周期tool handle。
- 新构建PID2920，started_at12:31:35.811UTC，随后独立Get-Process确认存活；参数/22 SHA/root审查在candidate-06b-build-start.json，进程记录candidate-06b-build-process.json。当前真实运行仍D1=false、有效失败4；构建后须正式启动、新心跳、Chrome一次BTC05同Run全链，不能直接宣称交付。

### 2026-10-18 12:48 UTC — candidate06b正式构建通过与启动

- wrapper与官方build-execution均exit0/passed：12:31:36.479921→12:47:25.500724UTC，15分49秒；UI/Host各1次、exit0。receipt SHA71df136232a4ff76b3dba8765f6d9bd19bc6d158b18f5441968b1ffa3bbb7e91，source51087/artifacts44，pluginhash仍f5c7f0a48b7a49fa3f36531c96df0a7bd27c8db23f5e25d9d8c5eb03050b3e8b。构建/源码/身份验证不等于真实研究成功。
- 复用05实际完整launch参数，先验官方stage/receipt SHA及22文件未变、无8047已有listener；start-candidate-06b.ps1于12:48:09隐藏启动Supervisor18168。完整args/model/receipt在candidate-06b-launch-start.json，root和search模型均gpt-6.1-sol，学习/技能/行动/持久callback开关保留。
- 当前只确认supervisor实际存活，尚未见新research心跳，不以旧11:47心跳或进程存在替代ready。启动完成后Chrome仅提交一次BTC05，终态只读capture同Run；ETH/D2/D3仍未签收。

### 2026-10-18 13:00 UTC — 新心跳后Chrome一次提交BTC-05

- Supervisor18168已启动全部服务；只读库确认main/priority研究Worker分别12:56:33/34新started_at，12:58:18新heartbeat、last_error=null，未拿11:47旧心跳代替。Chrome旧页debugger unattached，文档恢复方法后在同一Chrome3开产品页，未重启产品。
- 核对BTC现货真实scope后只点一次“更新当前资产研究”；原trigger source_ref明确owner-command前缀，保存GET原命令回执与SHA。command984eafec-1a17-42ec-9e16-07e54f8d1d46 / request riskresearch_e6008f9318734888916c67858adc2df11662e61e / Run run_c7826a62a26b4e4abaaba1c88019a577。PC原回执/截图pc-accepted.jpg保留，进入同Run进度。没有用自动Latest或重复POST代替。
- 一次长命令被自动审批策略拒绝，未执行；改为可审阅的本地start-observation.ps1后执行成功，仅GET和只读观察。observer隐藏PID6008、进程/日志落盘；若观察器退出只恢复同一Run观察，绝不重提研究。当前running/native尚未链接，D1=false、原有效失败4保留。
- D2纯比较候选只读审查发现allowed_sides约束与冻结预测/本次比较两个cutoff必须接线，完整V2Action/review尚缺；均未导入产品、不算完成。当前22份产品输入继续冻结，等待本次真实结果，不再构建或追加可选测试。

### 2026-10-18 13:10 UTC — BTC-05首次baseline失败，保留第五次有效失败

- 同一Run13:09:59.436755终态failed/research_baseline_http_refused；原生seq6 turn/end在13:08:09.311已明确同error，研究MCP日志POST /baseline=503。没有模型输入/完成、review、报告、Action；一次capture_same_run在终态执行exit1，原11门与review5门均未过，仅owner identity true，snapshot false。原生压缩日志已冻结SHA dfade5b9ba564892d8fd56f2318d523f3173bdfe2fec8cf68b7a056289ede295；PC失败/原任务页及完整依据回读保存，未点重试。
- 唯一spot_market_facts reservation13:08:09.058312→.224368失败，持久错误spot_research_original_stale / new_committed_source_required / storage / retryabletrue。最新当时可见candle close13:05、known13:05:56.698468，年龄189.058–189.224秒越过实际180秒；13:06独立HTTP采集ReadTimeout，13:08新批known13:08:17.929013晚8.704645秒。spot查询窗口null，动态生成，非固定窗口自然过期；不得回填后来数据、放宽门限或称SDK未配置。精确只读证据stale-source-review.md。
- 源stale并不单独解释503：deliver按现有代码应记录真实terminal error并汇总hard_gap，但原日志只有一项reservation，无其他首wave timing/后续calls，route泛Exception未保存底层异常。当前先审查并行准入及错误路径，不能直接猜成网络或加重试当修复。22产品输入仍冻结；本次未走callback，不能称已测出新memoization实际效果。
- D2候选修正完成：完整冻结allowed_sides/适用风险限额，forecast/comparison双cutoff及显式price基点；仅3个artifact合成反例单次通过0.006s，未导入产品。publication-seam只读图指出完整V2Action/review/anchor/account隔离仍缺。D1/D2/D3均未完成，下一步仅修已证实的baseline主线阻断，不扩成全库优化。

### 2026-10-18 13:24–13:37 UTC — 当前安装归档、并发反例和PC说明修复

- 修改产品前严格封存BTC05 exact candidate06b安装：capture07只一次producer exit0，417真实payload / 420 installs，独立scope verifier exit0，prep SHA628b7886f590d45657da6a35dfbb15635ae916459a72e5bbc4c32f3f1e3658fc，无历史capture/wholeDB审计。包装器初次解析因PowerShell大小写键冲突失败，producer尚未执行；改tuple列表后只一次producer。official stop-product exit0，数据/日志保留，未假称新候选已启动。
- 两distinct live invocation真实临时SQLite反例单次RED：1 failed /29.27s。实际完整auth入口已持BEGIN IMMEDIATE；受控暂停其reader，第二调用得到SQLAlchemy OperationalError/SQLITE_BUSY(5)，仅首调用timing、completed reservation、adapter各1。测试busy_timeout100ms避免等生产5秒；没有mock.raise。原BTC05底层异常被旧route吞掉，本反例只证明机制，不能冒充取得其唯一原异常。下一窄修复使用既有issued PreparedOriginals锁外认证+writer精确复核，保留最后权限/取消/预算/时钟/幂等与postwrite；不全局串行研究、不调超时、不绕认证。
- PC两实际页面回读反例先RED；修复后Termination+Messages49共8项一次GREEN /5.47s。结构化baseline错误优先中文，确知英文系统兜底有映射，未知原因不猜；原始英文/错误码保留，cancelled与更新基础终态优先。root已读两源实际改动，尚未新构建/Chrome复验，证据pc-failure-applied-checks.json。
- root另补baseline泛异常诊断：两个反例均先因缺诊断RED /4.03s；实现后加原bridge授权回归共3passed /3.70s，Ruff F/I三个文件通过。日志只保存异常类/模块/帧位置/原生SQLite码，不记录message/SQL/参数/局部变量/headers；既有503响应保持。root-diagnostics-and-PC-review.json保存SHA/命令/边界；这不恢复旧异常，也不等于已修并发或D1通过。

### 2026-10-18T14:02:00.0487509Z — candidate07正式构建开始

- 并发准入最终9passed/121.60s，source lease正负门并入；此前中间DTO属性接线失败保留，修后当前hash重验通过。两个后端源和新test Ruff F通过。root审查实际query/timing/issuer/readset/fresh/commit/own取消，独立审查同SHA未发现阻断。PC与安全诊断直接门已记录，未扩大测试。
- root发现新source lease默认会持有无关历史版本HANDLE并在writer遍历，改为复用已有defer→RO完整认证后extend_selected→prepare后seal→writer→finally close，不删初始原件认证。适配器返回后的持久化仍是原路径，未宣称全部SQLite写路径优化完成。
- 29项旧修复与新输入核对SHA并冻结；当前06b严格capture07 prep SHA628b7886f590d45657da6a35dfbb15635ae916459a72e5bbc4c32f3f1e3658fc。复用参数化build-candidate-06.ps1、fresh candidate07输出、hidden PID14760，参数/输入/最终result路径及stdout/stderr均落盘；未加可选wholeDB审计、不重建历史全部安装。
- 正式构建通过后只启动本候选：新worker心跳、Chrome旧失败页确认新说明、一次新BTC06命令、同Run完整正常链。既往5次真实失败保留，D1/D2/D3仍未签收；正常报告/审核/Action/PC通过后再ETH与D2，禁止以本条构建开始代替交付。

### 2026-10-18T14:16:44.5186582Z — candidate07正式构建通过与启动

- 官方build-execution和持久wrapper均exit0/passed：14:02:00.4972518→14:15:51.2325942 UTC，13分51秒；UI/Host各1次、exit0，source51884/artifacts44，plugin hash不变f5c7f0a48b7a49fa3f36531c96df0a7bd27c8db23f5e25d9d8c5eb03050b3e8b。receipt SHA3bdcea6e8b6fc81d6912a71af94037e4f4f8fd6092655f44b3a51292d584f07c。构建退出不等于D1通过。
- startup先验receipt真实SHA、29输入均未变及8047无listener，复用原官方flags/gpt-6.1-sol，不改预算。hidden supervisor21264启动，模型/参数/日志/原receipt身份在candidate-07-launch-start.json。等待新研究心跳，不拿旧服务记录代替ready；准备Chrome先复验旧失败说明，再一次BTC06。当前5次真实失败仍保留，ETH/D2/D3未签收。
- 等待期间只核D2公开数据可行性：官方position-tiers可取档位；私有真实费率非明确假设paper的前置；未来funding指示与历史realizedRate分开。当前候选一律要求funding_schedule_ref会形成不必要成交门，后续按既有批准模拟边界拆开entry资格与settlement完整度。详细依据/链接在D2-preparation/instrument-source/FEASIBILITY-20261018.md，未改当前产品或新建账户/订单。

### 2026-10-18T14:28:18.530310Z — 新Worker心跳后Chrome一次提交BTC-06

- main/priority研究Worker分别14:25:14.857744/14:25:13.801513新started_at，14:27:05新heartbeat、last_error=null；两harness guard实际exit0/originals_verified（约86.9秒），未拿旧13:24心跳或仅process healthy当ready。候选07的29输入仍冻结。
- Chrome同一页reload新静态产物，原BTC05基本和一次完整原件回读都显示准确中文“基础材料请求被拒绝”，不再英文兜底+“执行原因：失败”；原任务0材料/1工具/失败保留。截图BTC-05/pc-candidate07-failure-readback.jpg，仅修复失败呈现，不当正常研究成功证明。
- 回今日研究核对BTC真实scope、原失败回执及更新按钮可用后只点一次更新。command 0bee8535-692f-48bd-b134-530b4a1f7942 / request riskresearch_d3fd5f86916678a7a2b198f047091f56f79d4ad9；DOM request ID与精确trigger source_ref=owner-command一致，GET原owner命令回执/SHA及accepted时间保存。初始状态pending_admission、run_id=null，PC明确核验条件；不是运行成功或已有报告。
- 隐藏只读observer PID10012跟踪同一请求，进程/日志/metadata均落盘；若观察器终止仅恢复观察，不自动重提研究。PC受理截图pc-accepted.jpg。后续Run绑定、真实native、review、report/Action与PC仍需实际通过；原5次失败、ETH/D2/D3未完成状态保留。

### 2026-10-18 14:32 UTC — BTC06真实Run已绑定、PC同身份进度

- 只读observer14:31已见request queued关联Run run_4c959cb8beb64747bad9e5d158bc0013/running/error=null；观察器PID10012存活、stderr空。pending admission已自然推进，没有重提命令。
- Chrome从这次原回执点击查看研究执行记录，实际URL #/progress?run=run_4c959cb8beb64747bad9e5d158bc0013&back=%23%2Fhome，与后台相同。API与研究进程3/3，任务进行中、报告未保存；pc-running.jpg保留。完整材料仍按需未读取，不为刷新进度反复进行全量原件核验。
- 当前尚无native/tool/model记录，不拿页面每3秒更新时间当研究新增进展。等待真实首工具和结果；29输入继续冻结。

### 2026-10-18 14:41 UTC — BTC06真实baseline已越过此前首工具失败点

- 同Run原生会话dsh_f6bfffb5abbd96449d6548950adbcf7d7d972b7008be147c90665c5a8e1a2d56已建立，deadline15:29:42.291136 UTC，未缩短实际研究预算。只读保留tool-metadata-latest.json：现货14:37:32、衍生品14:38:02、历史14:39:22各completed且error_json无错误码；原生tool_calls_started继续增长至5，交叉资产与另一衍生品调用已准入。
- 这是本次真实数据调用进展，不是完成研究/独立审核/报告或Action。29产品输入继续冻结，未重提交、重构建或追加可选测试；同Run继续等待原生输出。D1仍未签收，ETH/D2/D3尚待实际完成。

### 2026-10-18 14:47 UTC — BTC06首个真实技能回调提交成功

- 五个baseline调用中现货、衍生品首项、90日历史与交叉资产4项completed/error_json为空；第二衍生品项真实failed/research_capability_timeout，deadline_ms26000，缺口保留，不重试整Run。native seq6 step/start在14:43:01，首model_input已保存，未把transport记录当模型完整分析。
- loaded callback skill_cb_351a8bc7906e7759104784829ce8e3461848986cd943608e2f6ebd86f58f242d 从14:44:57.764049到14:47:03.232567，共125.468518秒，真实completed/first_result_committed/error=null。此前BTC04对应回调434.23秒失败记录仍保留；本次成功只证明该真实回调通过，不代表全部callback或研究终态已通过。无需为已完成阶段追加stack或测试。
- 同Run继续，源冻结、没有重复提交。独立审核/同Run报告与行动/PC、ETH、新永续D2和学习D3仍未签收。

### 2026-10-18 15:13 UTC — BTC06现货证据步骤提交，继续真实模型循环

- execute_step callback skill_cb_7b4123bdef9e769f1893a33c99738cc6ab4fca045f44371f573f5176e34ab890从15:00:24.813143到15:03:14.985485，170.172342秒，completed/first_result_committed/error=null；executed node_id=spot_evidence 15:02:50.628807已保存。这是实际步骤原件，不是仅声称采用skill。
- 原生decision_hub_research补充spot调用及decision_hub_skill执行均有tool/result isError=false；另读取causal-synthesis、macro-calendar、market-structure，tool/result均isError=false。只读技能文档不冒充已完成宏观分析或独立复核。model_input/finish5各条，native332继续；没有输出模型私有思考、凭证URL或全文prompt。
- 每30秒只读observer持续保存语义变化。当前还没有报告/Action，D1保持未通过；没有新增构建、测试或重提研究，29输入冻结。耗时将计入真实PC产品可用性，不能用后台async掩盖系统自身成本。

### 2026-10-18 15:30 UTC — BTC06原Task截止失败，第六次有效失败保留

- 原Task deadline15:29:42.291136 UTC，Run15:29:49.014317 failed/provider_timeout，artifact=null。真实9轮model input/finish、6次数据调用（5成功、1衍生品26000ms timeout）、loaded callback及spot_evidence executed原件已保存，仍未完成独立审核/报告/Action。一次capture_same_run exit1，仅owner_identity和real_evidence_and_tools通过，snapshotfalse，D1=false；没有重试、伪造成功或称SDK未配置。
- 新execute_step callback15:28:08.799932受理后尚在认证即遇原截止。实际lease_owner skill-callback:22064的单次栈证明当时在parse_fred_cpi_calendar HTML parser，经read_cpi_schedule_original/collect_cpi_pre_event_context/event validation/read_prepared_v3/research_skill_nodes._deadline/_gateway/list_in_session/_stages/prepare_callback；只证明该采样位置，不把全部耗时归因于此。此前API18184一次栈没有匹配认证帧，不重采样凑结论。
- runtime-phase-timings.json分离实测：skill文档读取本身约0.01秒，多轮model_finish到下一model_input约150–160秒，模型返回约85–90秒。静态核对provider绑定/input/finish认证不在candidate06的skill-only event reuse scope。下一步窄核查纯解析复用与重复原件认证，不删宏观输入、不换SDK、不延长本次已冻结截止或缩减角色。
- Chrome同原Run显示失败、报告未保存；原任务页中文超时与恢复入口截图pc-failure.jpg保留，未点重试。归档capture08仅当前candidate07/BTC06 exact安装正在执行；源仍冻结。ETH、D2永续主线、D3学习继续未签收，目标保持active。

### 2026-10-18 — BTC06归档与停止，准备窄修复

- terminal native SHA3c9593cf2404eea31a688434ea18531a0fb4c2b3f776756f1d2a0df993318a4a，原截止/回调及证据存terminal-cause-metadata.json；第二execute_step最终expired，未在Run失败后伪造步骤成功。两个此前callback真实completed仍保留。原生失败日志仅复制本地，未输出prompt/思考/凭证。
- 当前candidate07 exactBTC06严格capture08：producer单次exit0，417 payloads/420 install_sources；独立verifier exit0，prep SHA7734341c2f0b2751276983586a70891f8f10d01cc991afac87bc1ee8bc9856c2，retained directory18f77ee609568dedccfc04c790579af6c0f482bc03e4b790af36decec4eeed30。无全库历史审计或重试producer。official stop-product exit0，保留数据日志，源尚未修改。
- 下一窄修复先证实重复纯解析计数与实际body输出，再保留bytes/hash、PIT、fresh permission及原件资格的前提下复用纯不可变结果；不把一帧采样当全耗时证明，不做新平台/盲目加超时或删宏观材料。

### 2026-10-18T16:03:16.9545456Z — candidate08窄解析修复已验证，正式构建开始

- 3ports源＋1新test：纯解析shared4entry，实际bytes/year/parser及helper身份为key，不缓存权限/完整prepared；history返回独立dict/list，输入/结果超缓存预算走原解析不拒绝。FRED feed2→1、history records4→2；真实RED2failed2.11s保存。root审查发现year int2026可误借float2026.0缓存，真实RED1failed2.29s；修为非exact-int走旧parser，原错误语义保留。
- 最终组10passed2.94s含既有PDF2项，RuffF相关4文件过。root误解组内已含旧PDF，又要求单独2项/2.03s，属不必要重复；原件保留，不再追加测试。中间SQLite fixture URL未safe_url被原件正确拒绝的失败也保留；只改fixture与三源静态格式/未用导入。checks SHA3748fe2537d3ffa14aabd21ccb219cbae674e8920af36435c36bb7f38e219e5c。
- d2仅一次fresh进程真实BTC06冻结context两独立RO快照，cold8.819875s/warm0.681066s，均含profile开销；两次各93SQL、22raw reads、3607971 bytes/4 refs，结果均等于冻结binding；DOL/FRED实际parse各1→0。未削原件读取/hash/PIT、零DB/网络/模型写。它不是整个callback/native效果，也未经过history reader；measurement SHA110a24c47686e0a3b78639aa6eb3e8399dd43d97abedb8bfaf00c54b3aea231b。
- root实际读3源、直接输出与语义证明，29旧输入均未变，33项SHA冻结；candidate08-root-review.json无剩余阻断，06旧runner参数化复用，不变官方build scope。capture08 prep7734341c...56c2，prior07 receipt3bdcea6e...07c，fresh candidate08输出。隐藏build PID15208启动，process/record/stdout/stderr/result均持久化。
- 构建/启动后才进行一次新BTC真实正常链、PC与ETH；D1仍false，六次原失败保留，D2/D3未签收。禁止构建中修改source或以解析速度/构建替产品通过。

### 2026-10-18T16:21:17.6374766Z — candidate08正式构建通过并启动

- build16:03:17.4610864→16:17:35.1111277 UTC，14分17秒；official passed、UI/Host各1次exit0，wrapper exit0/errornull。receipt SHA7bcccd55664d0dac5feb3e9850695614427ddd3d188cc82b75ae2b5dd66ec316，当前receipt sources1639/artifacts44；保持此字段口径，不与retention文件总量混用。普通Vite chunk warning未当新任务。
- 启动前33输入均未变、receipt SHA匹配、8047无重复listener；官方原flags及gpt-6.1-sol、原预算不变，隐藏supervisor25248。startup/proc/stdout/stderr/receipt身份持久化，等待本次新Worker开始与心跳，不拿candidate07旧心跳代替。尚未提交新BTC，D1仍false/既往6失败保留。

### 2026-10-18T16:34:14.683040Z — 新Worker心跳后Chrome一次提交BTC07

- main/priority真实新started_at分别16:29:44.973541/16:29:46.360798 UTC，16:31:29新heartbeat、last_error=null，区别于上一candidate07的14:25旧记录。启动约8.5分钟后真正就绪，未把supervisor警告或process healthy当ready。33输入继续冻结。
- Chrome3同一PC标签reload新静态产物、从原失败页回今日研究，核对BTC现货/OKX一分钟scope，只点一次更新当前资产研究。DOM request riskresearch_fa74c60ef021379e17712d54197841afdf84dcbe与只读trigger source_ref=owner-command:4ab68aee-857e-47d6-9259-2638f35f08a1和GET原命令回执一致，accepted_at采用envelope字段，不用null的嵌套字段。初始run=null，正在核验条件；尚无成功结果。
- command/owner raw与SHA、pc-accepted.jpg保存于BTC07，隐藏只读observer PID15396跟同一请求；观察器失联只恢复观察，绝不重提研究。等待真实native/审核/报告/Action/PC，成功后ETH。既往6次失败以及D2/D3未完成均保留。

### 2026-10-18 16:36 UTC — BTC07同请求自然绑定Run并在PC打开

- Run run_754fdcb2ef6940bebdcf6dcaa1815494真实running，观察器16:35:54已读回，同request未重提；Chrome从原回执查看执行记录，URL和任务一致，页面基础状态进行中/报告未保存，pc-running-bound.jpg保留。pc-running.jpg是路由初次加载态，不能当运行内容已读取证明。
- native/tool/model尚待实际执行记录，不拿每3秒页面时间当新增研究进展。33输入继续冻结。

### 2026-10-18 16:52 UTC — BTC07基础材料与首个loaded提交

- 真实现货、首衍生品、历史、交叉资产4项completed/error_json空，第二衍生品research_capability_timeout/capability_deadline/transport/26000ms失败保留。原生dsh_4a03d90ba9c8fff0259004f8945907cc5ec3dce641ae3524ea6fa496da6e6e38、原deadline17:35:21.092806 UTC。
- loaded callback16:50:08.156945→16:51:48.647208，100.490263秒，first_result_committed/errornull；首model_input已保存。基础wave间隔仍与BTC06接近，不以单段context测量宣称整链提速；只读核查该Run是否使用历史retained source/cache实例，以界定实际生效层，未追加测量/stack/测试或改源。D1仍false、33输入冻结。

### 2026-10-18 16:55 UTC — BTC07首轮模型返回、来源版本风险只读核查

- 首model_finish已保存，native166/工具准入6，同Run继续。针对wave间隔未明显缩短的风险，仅查本Run精确graph/event原件：三parser manifest SHA均是candidate08当前值，forecast model_recipe.history_codec_sha256也是新版history；普通history importer复用已载ModuleType，未见旧reader静默回退。不能由较早采集时间或wave间隔断言cache没生效；实际hit/eviction与独立publication owner路径未取证。未追加测量/stack/测试/改源。
