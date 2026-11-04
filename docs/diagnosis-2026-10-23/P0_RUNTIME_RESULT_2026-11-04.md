# P0 恢复结果与剩余阻断

记录：2026-11-04T15:42:59.092124+00:00。范围仅为2026-11-04修订计划的P0。原大目标已清除，当前新P0目标仍active；**服务恢复已通过，行情采集仍阻塞，P0不标全部完成**。不启动P1自然4h观察，不扩展旧性能、训练或回测。

## 已验证的结果

- 原官方 `infra/dsh/run-dev.ps1` 启动新launch `20261104T153521975Z`。运行源码HEAD `c30b79f93d526cd21b1d273217def889dce5c388`，启动时工作区干净，四份官方脚本SHA已核对；证据 `D:/DH-P0-20261104/accepted-source-pins.json`。后续本报告提交只含文档，不倒改本次启动来源。
- 实查官方recorded/observed均running、ownership verified；supervisor PID `14080`、启动ticks `639294033178408668`。十个受管角色进程的PID和ticks、子进程及监听见 `observation-final.json`，不使用旧PID冒在线。
- API `/health/ready`、`/v1/operations` 和网页入口均HTTP200。心跳如下（UTC，观测约北京时间23:39）；这只是本次在线验证，未证明长期稳定或所有数据源健康。

| 服务 | 状态 | 最后心跳（UTC） |
|---|---|---|
| hub-api | online | 2026-11-04T15:39:49.955563Z |
| hub-realtime-worker | online | 2026-11-04T15:39:51.221793Z |
| hub-research-worker | online | 2026-11-04T15:39:51.458664Z |
| hub-research-priority-worker | online | 2026-11-04T15:39:51.348685Z |
| hub-documents | online | 2026-11-04T15:39:51.473180Z |
| hub-historical-worker | online | 2026-11-04T15:39:49.939568Z |
| hub-evolution-worker | offline | 2026-11-02T16:03:55.863060Z |

Evolution由本次DEV显式LLM0策略禁用，实际未进入启动/补起列表，supervisor记录`disabled_roles=[evolution]`。Operations仍显示其旧offline行，未伪造心跳。realtime的mode仍为`fake`；positioning使用独立的公开行情采样器，采集质量必须另验，不能凭这个心跳把任何行情值当真实可用。

## 新采集轮次已发生，但数据不可用

新snapshot `snapshot-20261104T153915811423-d116fd14211d99df.json`，as_of `2026-11-04T15:39:15.811423+00:00`（北京时间23:39:15）；SHA256 `d116fd14211d99dfe3f4f33d2b225a840bcf2c83d055704b7be09c13f5d07d58`，pointer与内容哈希已逐字核验。晚于旧11月2日16:01:32 UTC，说明后台确实运行了新一轮，不代表采样成功。**BTC/ETH共28项metric全部error，source_times为空，状态unknown**，缺失/过期原因完整保留，不回填旧值或生成假概率。M1仍not_qualified。

有界核查 `network-probe.json`：电脑既有HTTPS代理127.0.0.1:7890在监听；按采样器同样代理分别读取Binance/OKX公开时间接口，均ConnectError/WinError10054（连接重置）；当前会话直连Binance也ConnectTimeout。证据支持当前访问链路不可用，不能进一步断言是代理节点、远端站点或网络策略中的哪一层。不是缺前端工具路径，也没有证据归因codexai.club额度。未改系统代理/节点、证书或关闭TLS验证。已向用户询问现有线路状态；恢复前不进行手动轮询重试或付费模型测试，既有5分钟后台采集保留真实失败记录。

## 历史保护与未发生的付费研究

- 原26条Run完整行、2485份角色输出元数据、3份artifact完整行哈希均保持；账户分区标识与state_version相同。只读核对mode=ro/query_only1/total_changes0，证据`before-state.json`、`after-state.json`。
- 恢复后Run计数26→27：新增 `run_fcd44af2f07f47d4915728435a3c76ba`，priority50/admitted、无lease。该记录在后台恢复后出现，未被研究通道消费；来源细分未在本轮继续诊断。旧priority50也未消费。不能写“Run完全无新增”。
- 角色输出2485、artifacts3、DSH links20、Evolution jobs34均未增加；活动研究与活动link为0。周期schedule、review_schedule、risk request/trigger仍0。父LLM0、两个研究通道MIN_PRIORITY100保持，没有发起新的人工研究或周期付费任务；这些是本地执行证据，未查询远端账单，不能认证供应商实际扣费情况。

## 启动修改、失败与驻留边界

本地代码提交`5e2219e`：run-product仅新增5行DEV且显式LLM0的Evolution跳过分支，其他模式原块不改。生产SHA256 `62653a78f04ce5fc1e0d527ec2f645efd20cca080b3825fa8b8551440e4523b6`。新增2个回归测试覆盖DEV0、DEV1、DEV未设、正式0四种情况；真实Main测试2PASS/0SKIP、Ruff0、三个D包装脚本Parser0，原启动脚本由测试AST实际解析。候选真实RED/GREEN及非作者C0/I0见launch-patch与startup-preflight。

首轮Git空白检查因新test的CRLF失败，但同批工具仍继续提交；这是执行编排失误，不记PASS。随后仅将新test转LF并验证Python AST相同，全部相关检查重过；纠正提交`c30b79f`，未amend/reset。原错误与前像保留。

第一次OS任务在6秒内因未继承Codex的pnpm工具路径而exit1；原attempt01日志/launch/profile/host-terminal保留。只在D启动脚本补齐既有node/pnpm/git路径，Parser0后复用同一任务再次启动，没有新增第二个常驻任务或完整发布构建。实际采用插件缓存，未训练。

当前任务 `DecisionHub-DEV-runtime-P0-20261104` 为当前用户Interactive/Limited、隐藏窗口、IgnoreNew、无执行时限、**XML核实触发器0**。初次task-observed把null数组计成1，原件保留，task-verified已纠正。该任务此刻Running，host-terminal尚未生成；`267009`表示运行中，不是退出码。运行宿主独立于此次工具会话，但未证明注销、睡眠/唤醒、系统重启后能自动恢复。未安装/恢复watchdog，watchdog.pause保留，安全停止/启动及中断恢复未新实测。旧11月2日实例退出原因仍UNKNOWN。

## 账户、周期及下一步

BTC/ETH仍为user_declared，模拟账户账本0；资金、保证金、模式、持仓未知保留未知。原API `POST /v1/decision-settings/paper-accounts` 可创建独立模拟账户，需初始模拟USDT、instrument_refs、execution_mode和simulation_acknowledged；创建时execution_enabled=false，后续绑定新的paper分区。不能把原账户类型直接改为paper绕过前置。详情见 `D:/DH-P0-20261104/account-next-step.md`。

周期标的/期限、频率、费用上限与停止条件尚未收敛，本轮未启用。codexai.club旧credits错误只证明该路由曾不可用，未认证具体key/上游账户余额，未重试模型。

P0剩余：访问线路恢复后由现有后台生成一轮有真实可用指标的snapshot，复核质量再结案。P1两个真实计划槽及一个自然4h评分、P2固定页面与选举补漏、P3双币三期限、P4原科研/数据要求均未据此冒完成。GUI本轮仅HTTP可达，未冒称页面交互验收。

证据根：`D:/DH-P0-20261104/`。私有official-start.log含登录入口，不在本报告展示。全部修改与失败留本地，未push。


## P0 阻断续记 — 2026-11-04T15:47:05.967537+00:00

前轮为对具名OS任务及PID/启动ticks的有效观察。本轮再次现场确认同一任务Running、supervisor身份相同且host未退出；未据观察超时重启。最新后台snapshot仍为2026-11-04T15:44:15.921783+00:00，双币各14项error/unknown，公开行情访问阻断已连续出现于三轮目标执行。账户/周期路径、离线证据、服务恢复与原本地提交已核清；唯一剩余P0必要项是有效行情，P1及长期恢复能力不冒验。

已向用户询问现有网络/代理状态，尚无线路恢复证据。本轮仅本地只读核对，无手动网络重试、模型调用或源码变动；不改系统代理/节点或扩大诊断。为停止自动空转，完成本次记录后将目标记为blocked（未完成），待用户提供线路恢复信息或外部访问状态变化再续接；现有后台任务保持运行，既有5分钟采集保留真实结果。工具最终状态以goal返回为准。证据D:/DH-P0-20261104/continuation03-audit.json及continuation03-task.json。


## 用户切换代理后重试 — 2026-11-05T00:00:51.909700+08:00（北京时间）

用户已切换代理并要求再试。本次两项公开时间接口检查：Binance HTTP451，OKX ConnectError；不能把响应码解释成已证实的具体国家、节点或账户额度问题。随后读取原后台新一轮snapshot：2026-11-04T15:59:27.915097+00:00，SHA256 574bd9eee2ea6667e6c3ad658ad155327a54f88c06d1cad97992673729244dcc，双币仍各14项error、source_times为空、状态unknown，无有效行情，P0未完成。当前同launch 20261104T153521975Z继续running/ownership verified，API/网页HTTP200，六个已启用服务新心跳online，Evolution仍明确禁用。

仅用户授权的公开接口重试和本地读取；无模型调用、手动采样tick、服务重启、源码/系统代理/节点变更或新付费周期。已告知当前线路仍不可用并询问再次切换；下一步仍是访问恢复后核对后台有效行情，不扩展其他支线。证据D:/DH-P0-20261104/proxy-retry-20261104T1558Z/initial-check.json及observation-proxy-retry01.json。前轮失败和blocked记录保留。


## 再次切换代理后的重试 — 2026-11-05T00:18:10.412417+08:00（北京时间）

本次公开Binance/OKX时间接口均ConnectError，没有沿用前次451判定。进一步仅检查一个普通HTTPS站点example.com，新系统代理127.0.0.1:7892同样SSL UNEXPECTED_EOF_WHILE_READING；7892由yeshayunCore监听，旧7890已无监听。证据支持当前新端口的HTTPS访问仍不可用，未确定节点/软件/协议中的具体原因，未关闭TLS校验或修改系统代理。

新增运行前置事实：realtime原PID21784/启动ticks639294034204446461/restart_count0仍在运行；采样器和funding客户端构造时读取并缓存getproxies值，后续trust_env=False，不能自动接收端口变化（positioning_live.py:145、positioning_live_full.py:142、market/positioning.py:251）。根据原7890启动配置与无重启事实，后台仍应沿旧地址；不能将其旧快照当成新7892线路测试结果。切同端口节点无需为此重启，换端口后需受控重建采样器或刷新所属worker。

未执行重启：新7892连普通HTTPS也失败，先重启不能解决该外部访问故障。待新端口可访问行情后，再沿原官方路径受控刷新并验证新有效采样；这项本地运行刷新明确保留未执行，不能写成只有科研门未过。当前后台任务Running，旧有5分钟采集继续保留失败。无模型调用/付费周期/源码变动，不扩大支线。全部原件D:/DH-P0-20261104/proxy-retry-20261104T161242Z/，本轮重试未完成P0。


## P0 当前结案结论 — 2026-11-05T00:29:13.286576+08:00（北京时间；覆盖上方历史执行状态）

**本次P0的服务恢复、账户/周期前置核清与新有效采样已有完整证据，可结案。行情仍部分不可用，P1–P4未随此通过。** 本结论不要求全28指标、全特征或模型合格；也没有用“仅有新失败快照”替代有效采样。

- 当前代理127.0.0.1:7892：普通HTTPS200；Binance时间接口451、OKX时间接口ConnectError。时间接口探针不代表同站所有接口均不可达，后续真实采集已取得部分OKX数据。
- 旧采样器缓存7890的问题已处理：只调用原Get-DevelopmentVerifiedProcesses核实owner、PID/ticks及实时父子树，再用原Stop-ProductProcessTree停止该实时树，残留0；原supervisor自行按原角色配置补起，未另造worker或写stop.request。旧PID21784→19652、restart_count0→1，其他九个角色身份均相同，源码未改。不是完整应用安全停止/重启或系统重启恢复验收。
- 原launch20261104T153521975Z继续running/verified，API/网页200；API、realtime、两研究lane、documents、historical均有新online心跳，Evolution明确禁用。原一次隐藏OS任务继续运行，watchdog.pause保留，不自动创建新的周期或系统启动触发。
- 刷新后后台自然完成采集，非手动tick：collection_started_at=2026-11-04T16:24:50.295815+00:00，snapshot as_of=2026-11-04T16:25:10.340718+00:00（北京时间00:25:10），SHA256 02447daaa41abc126b56309667be8204491288554178792757cf0b409f632554已核同。BTC 2项成功（OKX OI/taker），ETH 4项成功（OKX OI/多空比/taker、Deribit DVOL）；具体真实数值、公开来源和抓取/周期时间在successful-metrics.json，已再次核对其非空数值和时点。比率为刚结束5分钟周期，DVOL为当小时值，不能统称旧值填补。
- **仍有22项error**，聚合binance/okx source_times仍null、full state unknown、M1 not_qualified，资金费等关键输入缺失保持未知。这里只证明部分有效新采样，不能据此宣称完整行情、概率预测、保护建议或自动周期可用。
- 旧26Run/2485角色元数据/3artifact哈希及设置identity均同，当前Run27（含此前已披露的新增priority50 admitted）、角色2485/artifact3/Evolution34均未增加；active run/link0，schedule0，RO query_only1/changes0。没有新付费研究或交易。
- 当前BTC/ETH仍user_declared，独立paper创建/绑定的原路径已核清，初始模拟资金、标的期限/频率、预算与停止条件尚未决定；未创建paper或假改账户类型。旧离线原因UNKNOWN保留，codexai.club额度未新探测。这些是已核清的前置/阻断，不是P0已启用周期的证明。

独立范围审计p0_exit_evidence：补齐6项真实值、来源和时点后，原P0“实际在线及新采样”证据充足；未发现其他明确P0必需项未证。独立数据核对p0_startup_safety确认六项真实新值及相应周期，完整行情/特征资格仍未通过。Root已实际读取同SHA原snapshot复核，不只依赖摘要或代理报告。

前轮失败及blocked记录完整保留。本次正文/双日志追加后做本地commit，再将当前P0目标标complete；工具返回为最终状态。P1两个真实计划槽/自然4h评分、P2页面固定展示与事件补漏、P3双币三期限、P4科研数据与长期要求继续未完成，未自动开启后续付费目标。完整停止/启动、断电/睡眠/系统重启自动恢复未新验。

本次证据：D:/DH-P0-20261104/proxy-retry-20261104T162132Z/（refresh-request、refresh-stop-result、refresh-observation01、successful-metrics、post-refresh-state、completion-audit）；当前在线/新采集原件observation-proxy-refresh01.json。源码检查复用未变版本已通过的2例/四配置回归、Ruff与Parser，不重复全仓检查/发布构建/训练。
