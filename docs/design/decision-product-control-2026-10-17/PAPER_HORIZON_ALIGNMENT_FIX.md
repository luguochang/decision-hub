# 核心缺陷：建议窗口与纸面持仓窗口对齐

状态：双路只读审查通过，进入隔离工作树实施；纳入当前BTC/ETH PC核心交付，不另起目标。2026-10-20。

## 事实与交付影响

- `decision/action_comparison.py:145-180,205-379` 的盈利概率、单位预期净收益使用完整4h/24h/72h终点场景。
- `application/perpetual_manual_execution.py:143-152,297-304` 把建议有效期同时用于PAPER协议T1和最晚退出时间。建议约一小时有效时，4小时参考策略无法按原窗口持有。
- 现有路径计算读取终点收益，不提供任意止损、止盈或提前退出所需的完整时间路径。不能把4小时盈利概率重标成2分钟或1小时盈利概率。
- 当前技术成交/结算可以单独验收；上述金融语义没有修正前，不能判定客户交易建议可交付。

## 本次选择：分别管理入场许可与既有仓位保护

| 时间 | 含义 | 约束 |
| --- | --- | --- |
| `latest_entry_at` | 该建议允许新入场的截止 | 不晚于revision.valid_until、target.window_end、原协议可接受窗口；过期禁止确认/入场 |
| `latest_exit_at` / 新协议T1 | 已确认纸面计划的最晚退出触发时间 | 对齐原forecast target.window_end；用户可明确选择更早退出 |
| 用户exit_at | 实际模拟退出触发时间 | now+1s之后，且不晚于已冻结持仓截止 |

新准备的PAPER协议覆盖预测目标窗口；确认及实际成交各自使用当前时间，继续独立验证原建议、当前head、设置、账户和有效期。`accepted_at`只证明原确认时间，不能替代实际成交的当前许可；`intent.quote_deadline`仍不得晚于入场截止。入场有效期结束后，已存在仓位的报价采样、止损/止盈、到期退出和结算继续执行。

审查确认当前manual持仓观察链没有撤回或设置变化自动退出watchdog；不能声称它已存在，也不能仅凭head的expired/completed推断撤回。本片保持现有入场变更拒绝，以及既有SL/TP、用户退出、账本保护；显式撤回自动退出属于独立未完能力。没有笼统忽略入场head检查或新增watchdog。

旧协议/回执不改写，不把历史T1解释为更长时间。新指引返回两个截止；读取旧准备时仍服从其原T1。

## 概率的产品表达

- 建议明确显示：参考策略按原预测窗口终点、假设成交及原固定成本计算。
- 手动金额、止损、止盈、提前退出组成用户选择的模拟计划；当前没有该自定义计划的独立盈利概率计算。不能把参考策略概率标成“本笔模拟胜率”。
- 短时技术回合只核验成交、保护、退出和账本；4小时预测效果继续由原4小时目标的真实到期数据评估。
- 保留明确多空建议和原三类概率；不修改金融数学方法、校准资格、独立审核或原始证据。

## 代码拆分与实施边界

1. 纸面应用服务：分别计算/冻结入场与持仓截止；确认与执行前继续验证入场许可，既有仓位管理使用冻结持仓截止。
2. 输入指引/准备采样：DTO增加latest_entry_at；未入场的准备采样到入场截止停止；已入场采样走原执行链并持续到退出。
3. PC：显示两个截止、参考策略的时间条件；用户修改exit/SL/TP时不声称已重算盈利概率。
4. 兼容：已保存协议和事件不迁移，不修改历史Run；新旧回执均有明确边界。
5. 持仓采样：现有读取最多512代，但未触发退出时episode游标不推进；在现有链中安全推进已经核验的采样游标或采用等价有界读取，保证4h持仓跨512代后仍能触发保护。不得用放大预算或跳过未核验报价解决。

当前Main构建38保持冻结；修复仅在隔离工作树进行。先封方案与对抗审查，再实施。合并前核对Main唯一测试编译修复c1228679已成为新before-image，旧审查包不覆盖。

## 必须通过的直接验收

- RED：当前实现把1小时许可限制为1小时最晚退出，4小时目标对齐失败。
- 新准备：1小时入场许可、4小时目标，协议/指引分别返回两个时间。
- 未入场：许可过期后确认及实际入场均用fresh now拒绝；历史accepted_at不延长许可；准备采样停止，报价窗口仍最多30秒且不跨入场截止。
- 已入场：仅入场许可自然过期时不强制按1小时退出；报价和保护继续；用户exit_at或目标结束仍正常触发退出、真实账本结算。
- 超过512次报价采样后，已核验游标安全推进且SL/TP/用户退出仍生效；退出意图未成交时继续保护重试，不声称必能在T1前成交。
- 既有入场head/settings/account约束保留；旧协议仍按旧T1，不能借新代码续期；不虚构当前不存在的持仓撤回watchdog。
- PC展示两个时间和概率适用条件，保持中文、原件绑定、单次确认/原回执恢复。
- 聚焦门完成后只做一次必要标准发布；随后首次真实BTC/ETH闭环。避免为已知语义错误消耗一轮新模型研究。

## 后续独立能力

自定义SL/TP/提前退出的计划概率需要带时间的路径模型与独立验证；本次不从终点收益凭空推导。后续方案必须给出输入、模型假设、输出概率、真实结果标签和校准标准，再实现。

## 审查依据与合并门

- acceptance_audit与tool_accounting_review独立收束，无P0；fresh-fill许可与跨512代采样为同片必修P1。
- 一小时来自`perpetual_research_horizon.PERPETUAL_RESEARCH_RUNTIME_SECONDS=3600`，属于研究/审核新鲜度，无配置入口；本片不扩研究TTL。
- `latest_entry_at`优先加输入指引DTO，不给旧持久化V1协议/intent加必填字段。新协议T1仍使用现有协议校验和身份计算。
- 当前38仅标准构建UI1/Host1通过，receipt明确native_execution_qualified=false/eligible_for_deployment=false；receipt SHA cab6441b1b46030a3194960d8797667cb96964426214e0b780f87a96f0688a6b；服务未启动、Run16未提交。38只作已通过构建的字节基线，不授予native资格、部署权限或产品验收成功。


## 2026-10-23 增量：既有全期限 PAPER 接口贯通

目标：普通及事件 PAPER 复用当前准备→指引→确认→队列→保护路径，支持已存在的4h/24h/72h，各自绑定原建议与target/window_end。Main49c冻结，仅ISO修改；不改金融数学、材料、研究轮次或自定义SL/TP概率。既有双截止和512代游标直接复用；提前技术退出不计为72h预测金融效果。

接口：现有prepare v1（普通）/v2（事件）的必填horizon放宽为4h/24h/72h。原4h context/display/intent继续省略horizon，解析为4h；非4h在上下文与后续命令加horizon，必须贯穿原revision、事件selection及target的期限核验，不回退4h建议。默认capabilities响应保持旧形状；新客户端显式请求期限能力扩展，获得supported_horizons，旧客户端仍读原4h响应。PC提交当前选择期限并显示原预测窗口概率条件。

- [x] RED：24h/72h正常prepare命令、普通/事件建议读取与guide→confirm→queue/protection贯通；现行4h限制应直接失败。
- [x] GREEN：ports/perpetual_manual_execution.py、application/perpetual_manual_execution.py、application/event_scenario_manual.py、必要input-guide、hub_api/perpetual_manual_paper_routes.py接通明确期限。旧4h回执和协议原件不迁移、不重写。
- [x] PC：api/perpetualManualPaper.ts及PerpetualManualPaperPanel/PerpetualAdvicePanel按能力与当前期限开放；旧capabilities兼容，24h/72h命令/恢复身份不得与4h错绑。
- [x] 定向验收：复用test_perpetual_manual_execution/input_guide/manual_eth、test_event_scenario_manual及对应PC/API测试；覆盖24h/72h各自window_end、旧4h字节、跨期限错绑拒绝、入场许可到期与原保护链。只运行本片定向测试及必要手写proof，不运行全suite/noEmit/build/install，不触发模型或正式库写入。
- [x] 保存beforehash、RED/GREEN结果与简短最终packet；Main本轮研究闭环后统一合入。

结果：普通24h/72h与旧4h正常队列共3P，签名API三期限3P，旧4h持久command/context原形1P；事件真实reader及旧4h链12P，明确synthetic事件事实边界下V2长周期消费链另2P；PC三文件43P。既有截止分离/512代算法未改，复用原证明。新增长周期保护均为短时技术退出，未证明24h/72h金融效果；未重跑native/模型、全suite、noEmit、build或正式库。8个生产文件一次只读增量审查无确切P0/P1。详细before/after与操作结果见artifacts/d2-paper-horizon-extension/packet.json。

## 2026-10-23 增量：实际 ETH72 pre-step 读快照期间的报告转交

唯一Run `run_13b596fd7295472d9db23713864d792d` 在591 step/end后追加592 `agent/inbox/spliced`，593报 `research_provider_native_context_invalid`。29份Provider输入绑定、570保护消息同ID原件/官方surface canonical、两child原prefix及8份research Provider proof均通过精确只读复核。使用该Run真实591/592前缀直接调用现有`retainedPreStep`，稳定591/591通过，读取快照591而live已追加592时，在`replaceRetainedRootContextMessage`的全事件相等检查处同码失败且未append；592/592通过。现场未记录inspect瞬间前缀，故此为已复现的合法追加竞态，不能声称取得了现场唯一throw stack。

最小接口：仅在`host/bridge.ts`现有retainedPreStep中，完整读上下文后若live已append则在同一current/controller/绝对deadline内重读完整上下文；每次都验证前次快照是新快照完整canonical前缀，以及新快照是live完整canonical前缀。历史改写/收缩、身份变化、取消及原deadline仍拒绝。稳定后同步make/canReuse/replace，保留原replacement严格全量相等与所有材料/Provider/金融边界。不按事件白名单跳过relay，不扩大预算或新增模型调用。

验收复用同Run封存原件及SDK纯`foldSurface/deriveEventMessage`；直接调用实际bridge prototype，不执行构造函数、不创建SDK Session。RED→GREEN要求591→592在完整重读后通过，稳定591只读一次；历史改写、重读期间取消、原deadline到达均保持拒绝且未append。结果及beforehash保留于`artifacts/d2-native-context-diagnosis/`。Main生产源继续冻结，不运行模型、正式库写入、fullsuite、编译或构建。

结果：实际private retainedPreStep的591→592由RED（原replacement拒绝、append空）变GREEN（完整read两次、正常替换）；稳定591保持单次read。历史改写、取消、原deadline三个拒绝对照均无append。ISO仅bridge一个生产文件18行净增量，单文件只读增量审查无P0/P1；Main同路径hash不变。独立packet及操作摘要在`artifacts/d2-native-context-diagnosis/`。此次不重跑模型，不把离线竞态证明称为历史唯一原因或native验收成功。
