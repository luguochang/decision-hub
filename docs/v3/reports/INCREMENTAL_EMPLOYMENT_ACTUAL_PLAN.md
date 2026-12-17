# T03/T04 就业首次发布接入计划（尚未实现）

2026-10-26。依据用户已授权的原系统增量交付路线。当前 ETH08 真实研究继续使用冻结的 Main；本计划不授权改变其源码、时钟、进程或输入。此切片补原总控 T03/T04 的一个缺口，不代替两类真实事件完整验收。

## 要交付的行为

原系统已有 NFP 日程、官方 BLS RSS 与文档捕获、已审核事件方案、actual 选支、watch、通知和原 PC。缺口是把就业官方发布原件转为可靠的 actual 向量。本切片沿这些现成入口接入，不新增前端、事实库、研究循环或来源连接器，也不把 CPI 九格复制为就业模型。

同一份已冻结、已独审的 NFP/release 方案只有在读取到来源、月份、发布时刻和度量口径匹配的官方原件后，才能由原 actual 接口选支。数据不足、时间不符、捕获晚于 cutoff 或修订身份不清时保留 unknown/未实现分支，不能填零、借共识、倒填 known_at 或改已发布方案。

## 官方格式与来源界限

已查阅 [BLS 就业发布归档](https://www.bls.gov/bls/news-release/empsit.htm) 和 [2026 年 9 月就业报告](https://www.bls.gov/news.release/archives/empsit_10022026.htm)。报告将住户调查与机构调查分开，并独立说明以往月份的修订。读取网页用于确定格式；尚未保存该网页的原始 HTTP 字节，也不声称在历史发布日期已知。

当前原件入口是既有 `bls-releases`、`official-feed.v2`、RSS 及同一 SourcePollAttempt 中的被选文档。只接受精确冻结规则中的 HTTPS BLS 发布路径，不用当前 BLS 时间序列回填历史首次发布。

## 数据选择（执行者决策）

- 分开保存当前参考月的非农就业变化（人数）、失业率（百分比）、全体私人非农雇员平均时薪的月变动和年变动（百分比）；不得混入生产/非管理雇员子群。
- 前两月就业修订单独保存：各自参考月、此前公布值、修订值和差额；不覆盖当前月首次公布值，不把“本次提及的前值”冒充当时原件。
- 使用 Decimal/明确整数字符串，保持发布精度；不从四舍五入后的工资水平自行制造发布的增长率。
- 原文、raw SHA、capture/attempt、声明发布时间、实际 received_at 与已提交 known_at 分别保留。原件解析不授予研究、通知或 PAPER 执行权限。
- 发布时期和精确时刻必须由冻结规则与原文共同核对。不得仅凭“发布日期减一个月”补参考月。自动生成 NFP 观察规则需要独立的可追溯时期来源，不能静默扩旧 CPI catalog。

## 实施边界

先实现纯文档解析，再接只读实际值入口。白名单：

1. 新 `packages/kernel/decision_hub_kernel/ports/employment_release.py`：纯解析与不可变类型，不联网、不读库。
2. 新 `packages/kernel/decision_hub_kernel/application/event_scenario_employment_realization.py`：鉴真现有 native capture、RSS/文档关联及 PIT 后返回现有 realization 合同。
3. `packages/kernel/decision_hub_kernel/application/event_scenario_realization.py`：仅精确新 adapter 分派；原 numeric JSON 与 CPI 分支保持。
4. 新 `tests/decision_product/test_employment_release_original.py`、`test_event_scenario_employment_realization.py` 与有限具名 fixture。受控转录、实际下载、历史 PIT 原件分别标注，不互相冒充。

开工前比对并保全 D 与 Main 的精确基线；D 是部分旧基点，不能假定与 Main 相同。若发现这四项外的生产依赖缺口，先定位具体接缝并补入此计划，不能扩大为全树同步。现有已提交优化和 Phase7 改动均保留。

## 验证与推进顺序

1. 先 RED：当前月/正负人数/发布精度；住户与机构及雇员子群不混；修订分开；缺字段、错单位、错月、错误官方域、多个候选时刻、错误时区/星期、重复/冲突值均拒绝。
2. GREEN 后，以具名原件验证实际 HTTP 文档格式；新收取时点如实保留，不倒签为历史已知。
3. 使用隔离数据库和真实 archive/capture/attempt reader 验证同次 RSS 选文、SHA、clock 顺序、cutoff、跨族、重放重复、修改规则与篡改原件。禁止在线兜底。
4. 沿同一个原 Plan 测试 not_due/unknown → 唯一 actual 分支，保留其后原 watch/通知/PC 接口；旧 CPI 规则、reader 和已冻结输出逐项兼容。新增文件 strict/Ruff 零诊断，旧债与新增诊断分别记录。
5. 非作者复核、精确本地提交之后，仍须按当前 Main 的合法历史保留、采用和构建流程处理。ETH08 本次报告、PC、导出及重启回读结束前不采用 Main。

## 尚未交付

本文件只有计划和来源格式核查，没有实现、测试通过、业务执行或验收结论。NFP 自动事前观察规则、真实预案与首次发布之后的后继研究、真实通知送达、至少两族事件、PAPER、四周评分和 14 天六组合等最终要求继续保留。下一执行顺序由当前 ETH08 纵向结果决定，不为此启动第二个付费研究。

## 2026-10-26 优先顺序核对

Root 另查当前[美联储官方会议日历](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm)：2026年10月会议为27—28日；当前[BEA发布计划](https://www.bea.gov/news/schedule)列9月 Personal Income and Outlays 在10月29日8:30 AM。后者不是未经核实的“10月30日”。这些是本次查到的页面日期/时间，没有保存原始HTTP字节，不当成产品已捕获的事前日程，也尚未据此核定精确UTC阶段时刻。

执行者据最近真实窗口决定：当前普通研究修复闭环后，先核FOMC与PCE的最小来源/事前规则接缝，再决定其与本就业切片的实施先后。NFP计划存在不意味着它应自动排在最近真实事件之前；全部事件族仍需完成，不因排序删减任何一族。
