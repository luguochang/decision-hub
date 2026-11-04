# 全量欠项、选举与持续预测整改实施计划

> 执行方式：沿本次用户授权直接实施，使用 subagent-driven-development / executing-plans 分任务先复现再修复；阶段提交与独立复核。这里的小批次不是新的缩减目标。

**Goal:** 完成原2026-11-01方案T0–T9及45项账本全部未完成内容，并修复最近会话提出的选举遗漏、概率解释、持续运行和固定页面展示问题；全部必要验收有证据后才关闭完整目标。

**Architecture:** 保留现有Python/FastAPI/worker和React Decision Desk、owner身份、历史报告与原数据。复用现有研究、计划槽、到期评分和公开采集，增量补事件日期/独立覆盖审计、固定状态摘要与运行缺口；不另造一套预测服务。

**Tech Stack:** Python3.12、pytest/Ruff/Pyright、React19/TypeScript/Zod/Vitest、现有Vite开发入口；不安装新框架，不运行完整发布打包。

**Spec:** 原`POSITIONING_SIGNAL_PLAN_2026-11-01.md`全篇、`EXECUTION_PLAN_RESET_2026-11-04.md`、原45项requirement-matrix及本次用户会话。本计划合并执行顺序，不删减原范围。P0已结案的仅是服务恢复与前置核查，不能代表本目标完成。

## 1. 当前证据与明确授权

- 原45项最近完整审计为23完成、6缺失、5证据弱、5反证、6条件未执行。逐ID原文/原状态/现状/证据/验收写入同目录`FULL_REMEDIATION_LEDGER_2026-11-05.json`；原状态永不就地改写，新状态另列。原已通过组件按源码/输入版本复用，不全部重跑。
- 2026-11-05凌晨默认DEV已恢复。00:25一轮BTC2项/ETH4项真实成功，其余22指标失败，full状态unknown，M1未合格；周期schedule0。代理换端口曾需刷新采样进程。不能写成行情或预测全面恢复。
- 19族目录、材料和测试共用闭表，遗漏联邦中期选举且无法发现名单外缺项；过去事件过滤和精确时刻必填又阻止最近日期型事件显示。
- 用户本次明确授权统一目标、文档、实施、自测、修复；此前已授权本地Git提交供复核。因此旧文档no-commit条目不阻止本地提交；不push。沿当前分支和既有checkout，源码修改前在研究空闲时用原官方入口进入维护，避免运行进程混用源码。
- 不新设付费数据源、不自动下单，不假改user_declared为paper。后续真实周期的初始模拟资金、标的/期限/频率、每日费用上限和停止条件在启用前明确；已经询问用户，等待不影响其余工程和免费自测。

## 2. 全范围验收账本

原T0–T9的45个唯一ID全部保留，逐项分别记`代码/离线自测/真实验证/独立复核`，引用旧原件或本轮新证据，禁止用文件存在、SKIP、未运行或其他期限的PASS替代。以下新增要求与45项并列，允许互相引用实现，不允许漏掉：

| ID | 本次补充要求 | 验收结果必须证明 |
|---|---|---|
| N01 | 真正无人点击的研究闭环 | 两个真实计划槽发现→准入→Run→独审发表→页面；一次自然4h评分，所有失败/错过计入 |
| N02 | 双币三期限逐格验收 | BTC/ETH×4h/24h/72h的实现、发表、到期评分与启用状态分别留证，不外推 |
| N03 | 采样/读取/研究周期/期限分清 | 页面刷新只有GET；5min采样、研究频率、运行预算、预测期限用独立文案和字段 |
| N04 | 固定可见的运行摘要 | 在线/离线/禁用/未知、每币数据时点/成功与缺失、陈旧状态及下次采样/研究状态不藏details |
| N05 | 最近发表与最近失败同时保留 | 旧概率标原窗口和已过期，新失败原因/时间独立展示；不把失败创建时刻当发表时刻 |
| N06 | 计划与账户前置显著可见 | schedule0=未启用、最后槽/下次槽、账户种类/待配置、额度错误的证据时间，不编余额 |
| N07 | 原后台驻留与中断恢复 | 原入口安全停止/启动、中断恢复、睡眠/重启边界各自实际验证或明确未验；旧PID不冒在线 |
| N08 | 代理端口变动可恢复 | 已运行采样器下一轮读取新系统代理，行情/tail/funding同步更新；mock transport不读系统代理，不盲重试 |
| N09 | 中期选举入日历 | 官方日期及有州级来源的关票阶段、计票/认证观察窗口；日期已知零样本仍显示 |
| N10 | 独立于catalog的完整性检查 | 独立必查manifest检出任意名单外事件、漏日期/阶段/辖区、未查或过期来源，不能目录自洽即PASS |
| N11 | 时间精度与近期事件 | exact/date/window、辖区/时区、未知结束，最近7天及开放窗口可见；不得编全国统一结果发布时间 |
| N12 | 选举影响概率的解释 | 事实、机制假设、实证条件概率分开；无合适样本/模型时概率未知，不套经济数据三情景 |
| N13 | 最近波动是否事前预测 | 逐Run核对发布时间、信息集、原概率/窗口与真实结果；没有当时预测就记没有，不事后补造 |
| N14 | 概率口径与资格固定展示 | 方向/路径尾部/保护先触/含成本盈利率分别标识；基准/条件/最终及未校准/未合格不混淆 |
| N15 | 外部失败仍可用的工程交付 | 公共采样、日历、保存与阅读独立于付费研究；额度/来源失败留原原因和分母，工程通过不冒真实研究通过 |
| N16 | 执行成本与全过程可复核 | 仅修交付缺口；相关RED/GREEN、命令、退出码、SHA、证据、阻塞与未执行逐项记录，本地阶段提交 |

## 3. 固定页面与事件设计裁决

沿原`ResearchSignalBoard`四区，在导航后、最新判断前放只读摘要；服务、实际数据时点、最后发表/最新失败、计划未启用/下次槽固定可见。桌面用紧凑网格，窄屏单列；不新增强制向导或重搭站点。使用现有operations、positioning、共享AnalysisRecords与schedule GET；每个请求失败独立标未知，不能被其他成功掩盖。

分析索引只补原报告已有的发表、冻结信息和目标窗口字段，旧报告无字段保留未知；不为摘要逐条重读全部认证正文。最近已发表与最近失败分别选取，按owner/partition/币种/期限隔离，防止上个账户的缓存短暂露出。研究读取和刷新均不创建Run。

新增`us_federal_election`保留原19族，独立coverage manifest不从catalog生成。日期型全国投票日没有统一北京时间，州级关票只代表该辖区；计票观察结束未知。最近7天展示是本轮实施选择，开放窗口不因起点超过7天消失。新获取资料的known_at用本系统实际获取时刻，今日补录不能变成11月3日前已有预判。

FEC日期表确认2026-11-03联邦投票日；EAC说明投票后非正式结果、计票核对与认证分阶段且各地不同：[FEC](https://www.fec.gov/resources/cms-content/documents/2026pdates.pdf)、[EAC](https://www.eac.gov/election-officials/election-results-canvass-and-certification)。财政/监管预期、利率/美元及风险偏好的传导只作为待检验机制，不直接推出币价方向概率。本轮不猜测赢家或认证完成时间。

补充源审计设计：`D:/DH-FULL-20261105/ELECTION_REPAIR_DESIGN.md`、`FIXED_STATUS_DESIGN.md`、`ORIGINAL_GAPS.md`。这些文件与本计划的实施记录一起存证，不代替真实测试。

## 4. 实施批次与精确验证

### A. 统一账本与维护前置

- [ ] 复制45项只读重建结果为跟踪JSON，添加N01–N16；检查45ID唯一、没有遗漏，每项带原证据和本轮计划。
- [ ] 在CODEX_LOG追加本轮源码范围、根因、方案、未核点；只读确认无running/leased Run、无active DSH link，保存旧Run/输出/artifact/设置身份哈希。
- [ ] 按`infra/dsh/stop-dev.ps1`停止当前DEV，核真实终态，不因观察超时重复启动。保留旧DB、owner、工作区、旧报告和私有回执；无付费任务时一次集中修改。

### B. 选举日历与独立覆盖

**Files:** 新建`packs/events/coverage.v1.yaml`、application下`positioning_event_coverage.py`/`positioning_event_timing.py`、`research/positioning_events/calendar_elections.py`；修改原catalog、cards/material、supplement追加入口、必要API投影、`api/positioningEvents.ts`和`product/PositioningEventCards.tsx`；新材料仅D盘新目录，最后改小索引。

**Interfaces:** `audit_coverage(catalog, events, manifest, as_of)`返回独立`coverage_audit`，包括缺event_key/未注册族/未检查或过期来源；日期事件`scheduled_at=null`，增加scheduled_date/time_precision/source_timezone/jurisdiction/window边界。旧精确事件、uncovered_families和原概率门保留。

独立预审补充：`application/perpetual_macro_context.py`的`_research_calendar`必须把上述日期/辖区/窗口和coverage_audit送入新冻结宏观材料，否则页面可见而研究仍只见null。把该文件及`freeze_macro_context/verify_macro_context`日期/窗口/哈希/旧v1回归纳入B；不改任何旧冻结原件。

- [ ] RED：名单外任意族、同族错日期、漏阶段/辖区、未来known_at、无清单、日期型/开放窗口、最近过去事件可见、无样本无方向概率。
- [ ] GREEN：独立纯审计及统一时间过滤/排序/展示；新D材料追加保原511条及旧measurement/surprise_history逐字，known_at不倒填，GET仍不采集/持久化。
- [ ] 运行上述新测试及`tests/research/test_positioning_events.py`、`test_positioning_event_sources.py`、`test_positioning_event_api.py`、`test_positioning_event_context.py`；前端运行positioningEvents/PositioningEventCards及相邻full事件回归。
- [ ] 实际日历显示选举、日期/州级阶段、未知概率、覆盖缺项；保存桌面及窄屏截图和新材料SHA，缺真实历史测量继续未完成。

### C. 固定运行、研究和计划摘要

**Files:** `product/ResearchSignalBoard.tsx`、必要新固定摘要组件/CSS；`application/perpetual_analysis.py`、`api/analysisRecordsApi.ts`的只读时点投影；`application/perpetual_research_schedule.py`、`api/perpetualResearchSchedules.ts`补last_slot时点/kind；相关Python/Vitest文件。不要改B的两份事件前端文件。

**Interfaces:** 分析行新增可选published_at、信息as_of、window_start/window_end与partition身份；schedule last_slot新增scheduled_at/trigger_kind，旧字段缺失兼容unknown。固定摘要用instrument.as_of作为数据时点，overview.as_of只作页面读取时点；不新增采集开始协议。

- [ ] RED：旧成功已过期+新失败同屏、零schedule、API离线/时间陈旧、部分采样、单个GET失败、owner/币种/期限切换和旧字段缺失。
- [ ] GREEN：固定摘要保留三列概率与资格，最近发表/最新尝试分离，计划时刻来自真实槽，不由request_id或创建时刻猜测；额度信息只能据真实错误显示。
- [ ] Python定向运行`tests/decision_product/test_perpetual_analysis.py`和`test_perpetual_research_schedule.py`；Vitest定向覆盖ResearchSignalBoard、AnalysisRecords、固定摘要与schedule，单worker避免内存风暴；运行前端类型检查。
- [ ] 原owner会话真实页面验证桌面与窄屏，刷新前后Run/command数不因GET增加，错误和陈旧状态在固定位置可见。

### D. 采样代理变更无需人工反复重启

**Files:** `application/positioning_live.py`、`positioning_live_full.py`及`tests/market_risk/test_positioning_live.py`/必要新proxy回归文件；保留现有provider错误和原始capture。

**Interfaces:** 公开实时采样开始时刷新adapter/tail/funding使用的系统HTTPS代理；同次完整采集使用一致地址，MockTransport不读取或覆盖系统代理。仅更新新连接配置，不修改系统代理、不自动切换节点、不新增网络重试。

- [ ] RED：已构造采样器从7890切7892下一次采集仍旧端口；同时覆盖代理移除、funding/tail同步、注入transport隔离。
- [ ] GREEN后运行相关live/full与tick回归；单次真实背景新采样记录来源成功/失败，不把局部成功变成完整特征/预测合格。

### E. 原45项其余工程、数据与研究欠项

- [ ] T0/T5/T7/T9：按账本复核已有child装配、独立互查、发表、旧owner阅读与真实页面；已修实现复用证据，欠真实双币研究留真实验收状态。
- [ ] T1/T2/T3：核对各源原始capture、缺日/日内缺段和PIT可见性；仅从原公开端点幂等补可获取缺口，验证CHECKSUM/manifest。特别核查2026-10-28两币1m/1h缺日与metrics缺段；不可获取不插值。完整实时特征/90天资金费/清算证据不足保持unknown。
- [ ] T4：核对真实M0/M1结果、合成防泄漏/镜像测试、月块统计、三阈值paper和登记表。有效not_qualified是研究结论；M2前置不满足不执行，不再训练到正，不再使用October唯一留出调参或重验。
- [ ] T6：复用已通过的R9完整真实1小时证据，仅影响组件确有变动才补受影响验证；stale与保护资格仍分开，未证保护收益不改PASS。
- [ ] T7：逐原要求核对六个真实回放窗口、提前/事后/误报及原件。没有事前预测写没有，不在事后新增旧概率；条件下找不到合格窗口如实留负结论和原缺项。
- [ ] T8/T9：保留全部原事件族、实测分级、三情景/公开共识及宏观PIT要求；surprise_history为空不能算条件方向概率完成。宏观角色独立判断/互查必须有实际Run原件，不靠测试虚构。
- [ ] 每个原ID完成前填入确切代码、相关测试命令、真实数据/报告/页面证据和独立复核；外部缺失及条件未执行保留，不以本段概述代替逐项验收。

### F. 真实自动闭环与期限矩阵

- [ ] 启用前核定paper账户与已保存partition、模型路由可用性及费用上限，沿正式签名命令；不修改原账户类型。预算未定期间继续B–E，不默认全开六组合小时调用。
- [ ] 先一个币种4h真实两个计划槽+一次自然到期评分，保存发现/准入/Run/复审发表/页面/结果关联；失败、额度、错过、跳过均有原因和分母。自然时间交给后台，代理不空转。
- [ ] BTC/ETH×4h/24h/72h逐格补实际发表与自然评分。评分未到期记待评分，未启用记未启用；不得改时钟或由4h外推。
- [ ] 验证完整DEV安全停止/启动及恢复后旧Run/评分可读，明确后台宿主、睡眠/注销/重启后的实际恢复方式。任何自动恢复设置必须可见且有终态，不仅写running。

### G. 最终复核与完整目标关闭

- [ ] 独立审查每一批规格与代码，修复重大问题；受影响测试通过后再作一次联调与真实桌面/窄屏自测。
- [ ] 本地阶段commit；CODEX_LOG及POSITIONING_EXECUTION只追加，D盘保留全部失败、RED、命令、退出码、SHA与未执行原因；不push。
- [ ] 45项+N01–N16逐项完成审计。保留有效负科研结论但必要未验、缺失、自然待评分和外部阻断都不算全目标完成；只有完整范围有证据时才更新goal complete。

## 5. Review Focus

1. 阶段/日期跨时区、未知结束、今日才获得的资料：不变成精确时刻或过去预测。
2. 目录自身漏族、来源未核或manifest缺失：固定提示覆盖未完成，不自证完整。
3. 最近已发表已过期且最新研究失败：两者同屏，概率不冒当前有效。
4. 页面GET、零计划、未知账户或额度：不自动创建研究/模拟账户或启用付费周期。
5. 新代理、部分来源、陈旧缓存、owner切换：失败如实呈现，采样恢复不授予模型/金融资格。

本目标当前仍active。计划、已实现、已测和真实验收在账本分别推进；本文件不是完成报告。

## FULL-FINAL-SCOPED-20261105：本轮执行检查点与后续门

代码检查点47913ca已包含两段原报告读取、原27行历史及独立日历筛选；21前端文件151项、全类型检查通过。后续仅2行未知时区文案及Dec30日期补录，Root12项回归和真实新卡通过；不冒称后续重新跑了全套。实际BTC/ETH固定摘要、27行、market和三日历、桌面/390窄屏已通过；坏旧报告、早期超时、四域incomplete保留。汇总FINAL_SCOPED_ACCEPTANCE.json不代表原45项全部关闭。

单次研究与新周期分开处理：已有BTC/ETH单次4h方法/账户和每Run估算10美元、3600秒限制可复用，不重放旧签名/旧deadline；不得据此扩成24h/72h或循环10美元预算。当前codexai.club密钥存在、历史相同路由，实时额度未知，没有发收费重试。原额度故障未有恢复证据时记录外部条件，不浪费时间重复整链。新周期另外待明确模拟初始资金、币种期限、频率、每日费用与停止条件；已有参数不重复索要。研究恢复后先最小4h主线两真实槽及自然评分，再逐个期限推进，不能以旧分数或模拟测试替代。免费采样保留在线，页面读取不启动研究。

## CONTINUATION01-SOURCE-CHECKPOINT：修复真实后台生命周期缺口

继续执行时发现原runtime手动驻留，无恢复触发；本轮沿官方installer XML+ensure机制安装当前用户登录/每分钟任务，D配置保留源校验和LLM0/minpriority100、默认不Resume。真实一次旧supervisor崩溃暴露子树残留，原安全门正确阻止重启；禁止通过放宽dead-owner规则清孤儿。采用最小DEV-only OS生命周期Job，让owner退出时系统回收其已创建子树，未知外部进程不纳入；先隔离RED/GREEN，再冻结提交，官方维护重启后仅做一次修后现场故障复验。无新模型、付费研究或系统重启；若新机制失败，保全失败并先恢复服务，不无限故障注入。

## CONTINUATION01-ACTUAL-RECOVERY-PASS：本轮完成范围与后续主线

DEV生命周期修复及真实空闲崩溃自动恢复已通过：source e9aa18e/33pins，42子进程系统回收、原定时任务自然新launch、6online/ownership verified、新采样、旧业务SHA与设置全同，人工补杀/重启均0。实际用户登录触发已配置但未注销/登录验证，睡眠/重启/busy Run仍未验，不另造长等待门。日程521及新卡已验，四域及其他数据缺口仍开放。后续按原目标先解决真实研究可用通道/已授权限制、新周期独立参数和剩余有限来源核对，再两槽与各期限自然评分；不重复已通过UI/原模型训练/唯一留出。

## CONTINUATION02-SOURCE-CORRECTION

原保持旧材料是保全旧包/研究，不阻止新版本纠正已证错误。新541保504非ECB与全部旧测量，逐条留17纠正receipt，不建时态overlay框架。EA未知TZ和混合排序/未测情景保护先RED后修。官方空闲维护后切索引、提交冻结，再原入口加载新Python与实际GUI；保LLM0/min100/schedule0，原崩溃恢复源码不变。四域/14族及真实研究主线仍开放。

## CONTINUATION02-ACTUAL-VALIDATION

本次ECB精度/未知TZ/未测情景/72h前置已由新官方runtime及market三日历/桌面窄屏实证，最终源类型0，原业务SHA同。每批先守门预检再GUI，原件和负证据保留。接下来的工作仍是原全范围：有限来源/数据缺口、可用模型与已授权真实研究、周期参数、两槽及期限自然评分，不把日历工程通过冒整体完成。

## CONTINUATION03-BLOCKED-AUDIT

本轮最后16→28独立要求采用/41项正负验证/实际API窄验已完成，541事件和所有测量历史保持，代码不变。模型恢复证据与新周期参数连续四轮未变化，执行阻塞审计通过；提交后goal设blocked，完整原45+16范围不改、不complete、不再扩源/公司/优化旁支。保留免费后台。恢复条件明确后先当前owner/settings与数据短预检，再已有授权单次4h主线；周期参数单独决定，两真实槽及各期限自然评分不拿旧报告或mock代替。
