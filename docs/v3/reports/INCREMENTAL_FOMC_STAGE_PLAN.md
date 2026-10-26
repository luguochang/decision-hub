# FOMC 来源时刻微切片：日期原件与预期阶段

状态：D 隔离实现已完成定向验证，待独立审查/采用；先真实 RED 再实现。Main/当前51/normal73226冻结，不读写DB、不启服务或模型。未执行agenda接线、真实会议预案或事件后复评。

## 目标与边界

服务最近的2026-10-27–28常规FOMC会议事前24–72小时研究。复用原Fed日期解析器，将真实日历日期与直接适用于2026的官方时刻规则组成纯不可变阶段描述。`scheduled_at`明确是derived/expected，原calendar仍date精度；不填成actual、特定会议已发布声明或已验证收益。

当前Main：`html_calendar.py:142–163`明确UTC午夜只是日期传输值；`perpetual_event_agenda.py`只输出`meeting_date/date_only`并保时刻缺口；`event_scenario_preparation.py:130–137`要求原agenda有非空scheduled_at并逐值相同。本模块不绕过这个门。scheduled_at本来就是未来排程，不要求actual发布已发生；新官方policy原件足以和日期原件合法推导scheduled datetime，明确derived/expected来源即可。Requirements§3/§4要求FOMC事前预案与真实事件闭环；本切片只补来源前件，不宣布T03/T402或两类事件族验收完成。

## 已收真实HTTP原件

全为Fed官方HTTPS、TLS校验、HTTP200、一般代理7892；正文、原wire、完整response headers与本次UTC收取时点按具名fixture保存。未以页面发布时间、HTTP Date、Last-Modified或footer倒填known_at。

| 具名原件 | URL与本次事实 |
|---|---|
| meeting-calendar | `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm`；2026-10-26T01:26:10.566143Z收取；body SHA `0e911e6fc012eed7364e3aefc62fbf8f63c14ec38b523330d3117e2814ee06ab`；当前2026含10/27–28，原date_only |
| 2026-time-rule | `https://www.federalreserve.gov/newsevents/pressreleases/monetary20240809a.htm`；2026-10-26T01:27:59.448039Z收取；body SHA `8524456cab557902085c2dc169c60c110f5ee73136c65097ab0cc12d56a6ea1b`；直接列2026会议及2027-01-26–27，并说明常规会议第二天美东14:00声明、同日14:30记者会 |
| october-calendar | `https://www.federalreserve.gov/newsevents/2026-october.htm`；01:26:11.444096Z；body SHA `cd77b493588632a42fee1d4f9aace7a9b6430e43d2ae76cce8880e9857e4e316`；10/28另列14:00会议与14:30记者会，作当前交叉证据，不替代statement规则 |
| standing-time-rule | 2013-03-13官方旧规则，01:26:10.925413Z新收取；保留研究来源，但不把其旧“有记者会即SEP”语境套给2026 |
| current-policy-rule | 当前policy-rate官方解释页，01:26:11.856261Z新收取；再次说明常规会议第二天14:00，作为交叉证据 |

生产计算只用前两份原件，双ref明确保存URL、receipt/body SHA与实际received_at。其他三份原件保留来源核查，不自动提升会议确认、SEP或actual状态。2024公告的日程原词是tentative，当前上次会议纪要可另证10月日期确认，但本微切片不抓更多资料来暗升确认。

## 最小接口与白名单

- 新`packages/kernel/decision_hub_kernel/ports/fomc_stage.py`：纯frozen dataclasses、原件字节/元数据校验、复用Main日期parser、解析官方年表与明确时刻规则；不发HTTP、不读文件/DB、不保cache。
- 新`tests/decision_product/test_fomc_stage_original.py`：按真实`__file__`加载D候选，其他依赖使用物理Main；不伪造路径，不加载旧D后端克隆。
- `tests/fixtures/fomc_stage_original/`：上述五份具名`.html/.wire.bin/.http.json`真实原件；反例仅测试进程内合成修改，明确不是新实采。
- 本报告：计划、RED/GREEN、范围、后续接线建议。

输入是不可变HTTP正文及真实receipt bytes；输出保calendar date/precision、两个derived scheduled阶段、双source refs、实际known_at与内容hash。未来发布状态仍expected，不能说特定statement已收取或actual已出。缺规则/适用范围/覆盖或取消时不给预期精确阶段；已篡改原件、错误来源、未来cutoff拒绝。时区固定由官方Eastern Time映射America/New_York，随日期DST；不固定UTC偏移、星期或季度。只生成statement和presser，不生成SEP。

## TDD与验证

1. 原日期adapter仍date_only，新增阶段能力缺失先用实际fixture得到清楚AssertionError RED；装配/import错误不计RED。
2. 最小实现后，当前10/28得到18:00Z/18:30Z expected，原calendar date精度不变，两个ref与新known_at可追溯；72h事前窗口包含两个阶段。
3. 有意义负例：UTC/naive时区、2027冬季DST、cutoff早于本次收取、取消/临时/notation、规则未覆盖、日期移除/最新覆盖、正文/receipt/source变化、时刻冲突/不明确规则、不可变与hash变化。不用定时器测试冒真实事件。
4. 仅新focused pytest、Ruff/原strict定向校验与400行/60行函数检查；不跑全项目/不影响normal73226。

实测顺序与终态（原失败均保留）：

| 验证 | 实际结果与原件 |
|---|---|
| 新能力首次RED | 1 FAIL / 3.25s / pytest exit1；候选尚不存在时明确AssertionError。`D:/DecisionHub-v3-development/temp/fomc-stage-red.log` |
| 首次实现 | 16 PASS / 5.98s / exit0；`fomc-stage-green-first.log` |
| 两条互相冲突时刻规则RED | 1 FAIL / 3.33s / exit1；实际错误为derived_schedule而期望date_only，非装配异常。`fomc-stage-conflict-red.log`及对应terminal |
| 首次封存focused | 18 PASS / 6.12s / exit0；`fomc-stage-green-final.log`及对应terminal，保留为review前证据 |
| review I1真实RED | 同日regular后追加cancelled或第二regular行，两例均错误输出derived_schedule；2 FAIL / 3.51s / exit1。`fomc-stage-duplicate-red.log`及对应terminal |
| I1修订后最终focused | 20 PASS / 6.70s / exit0，原18例全部保留；`fomc-stage-green-r4.log`及对应terminal |
| 新文件Ruff | exit0，诊断`[]`；`fomc-stage-ruff-r4.json`及对应terminal |
| 沿Main原配置定向类型 | 2 files / 0 errors / 0 warnings / exit0；`fomc-stage-pyright-r4.json`及对应terminal |
| 本地原件闭包与尺寸 | 5份HTTP原件的body/wire长度与SHA均吻合receipt。生产266行、最大函数55行；测试340行、最大函数35行。`fomc-stage-quality/fixture-quality-result-r4.json` |

类型配置从物理Main `pyproject.toml [tool.pyright]`逐项读取，保留原strict及原reportUnknown等既有配置，未声称默认所有strict规则全开。第一次配置使用绝对include被pyright忽略、分析0文件的输出保留为`fomc-stage-pyright-first.json`，不计通过；改为相对include后真实分析两文件，先7个诊断再收口至0。生产函数分拆仅为60行限制。测试候选由其真实`__file__`定位，日期parser由pytest的物理Main root导入并逐路径断言；测试本身无写死D/Main工作树路径，采用后仍按仓库根定位。

复现命令使用物理Main `.venv/Scripts/python.exe -X utf8 -B -m pytest -c <Main>/pyproject.toml --rootdir=<Main> -o pythonpath=<Main> -p no:cacheprovider -p pytest_asyncio.plugin <D>/tests/decision_product/test_fomc_stage_original.py -q`，进程设`PYTHONDONTWRITEBYTECODE=1`和`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`。无HTTP/browser/SQL/model调用。测试内改写仅内存synthetic_unit_revision反例，具名真实fixtures均未改封。

## 纯接口

`FomcHttpOriginal(body: bytes, receipt: bytes)`输入官方正文与实际HTTP回执；`derive_fomc_stage_schedule(calendar_original, policy_original | None, *, meeting_date: date, as_of: aware datetime)`输出`FomcStageSchedule`。输出包含meeting_date、calendar_time_precision=`date`、status、stages、source_refs、known_at、reason_codes及payload_hash。每个阶段为policy_statement或press_conference，含scheduled_at、basis=`official_date_and_policy_rule`、publication_status=`expected`、source_timezone与双source_refs。每份ref绑定URL/body SHA/receipt SHA/实际received_at。`stages_in_window`沿原开闭边界选取，不建立时钟/定时器或权限缓存。

调用方仍须通过原采集/存储读回验证HTTP原件来源；本纯值校验不是认证缓存。规则缺失、多条/冲突、未覆盖日期、取消或非regular标记保date_only；当前calendar已移除日期则not_in_calendar。没有policypayload的旧上下文不输出新精确阶段。HTTP原件包括要求保存的真实公开响应headers（未输出cookie值）；未包含owner/provider凭据。

## review I1修订

Root非作者复审实际发现同份日历重复同日期时，首条regular会掩盖后续Cancelled。先添加真实原件的纯内存克隆反例并确认实际AssertionError RED，再仅改`_meeting`收集该year/date全部matching rows；只有恰一条记录才能使用其regularity。零条结构未知或多条不唯一均保date_only，原Main parser/合同/agenda不变。取消、重复regular两例均拒绝，避免仅特判取消字样。此前18个断言未改。

review前scope `6b01ec60c1c20274dae91d6e054e7a8e61e060be7b8e0622fab8f049baa9f81f`与所有原HTTP fixture不改；三份review前源码/测试/报告按原封SHA精确还原并核验保存在`fomc-stage-quality/before/`，其before-receipt明确匹配原scope。新scope另存，待Root复审I1后才允许精确提交，尚未stage/commit。

## 接线落点

交Root/B供原agenda/catalog/planner接线：用原official schedule reader鉴真后的calendar原件及同源时刻规则原件形成描述，按原`start < time <= end`选择预期阶段供72h预案。后续原agenda仅在明确持有这份新policy original、常规会议/适用日期匹配且来源有效时，合法合成scheduled_at，并让既有preparation按原值/引用核验。新阶段原件保双ref和derived来源，原calendar原件仍date精度；未带新policy的旧FOMC上下文继续原meeting_date/date_only，不暗改旧报告。不能把未来仍expected当永久不能进入scheduled_at的新门，也不能伪称statement已捕获。本作者不改B独占的calendar/agenda/PCE dispatcher；统一接线沿原系统，不建新事件系统。
