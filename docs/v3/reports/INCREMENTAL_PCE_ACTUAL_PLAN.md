# PCE 首次发布原件纯解析微切片

2026-10-26，Root 已授权在 D 隔离实现，不修改 Main、既有 51 路径候选或旧 PCE 11 路径包。本片只完成原文解析，不代表 T03/T-403、Actual 接线或两族事件闭环完成。

## 来源与需求

- Formal `docs/v3/01_REQUIREMENTS.md:43,55` 要求 CPI/PCE/NFP/FOMC/GDP 事前情景与事后解释；`TASK_MASTER_LIST.md:95` 的 T-403 要求 Actual 映射到已定义情景。
- Main `docs/design/decision-product-control-2026-10-17/05_IMPLEMENTATION_PLAN.md:161,167–169` 要求参考期、单位、精度、发布/收取/首次可用时间及首次发布/修订分开，不能把 PCE 标题识别当作收到 Actual。
- 既有 ISO `artifacts/d2-event-family-sources/packet.json` SHA `da059e10a20466a4ae777e09d066c2de568e33dc6ab9c4c2db476aeea7affa9c` 只接 PIO 日程；本片不改它。
- 参照 Main `ports/cpi_release_history.py` 的明确参考月/出版时钟，以及 `application/event_scenario_cpi_realization.py` 的月度发布语义。后者的 RSS/capture/attempt/PIT 鉴真留到后续 adapter，不在纯函数内伪造。

已于 2026-10-26 新收取 BEA 官方 2026-08、2025-08 PIO HTML；每份原字节和 capture JSON 在 `fixtures/sources/pce-release-originals/`。两次均 HTTP 200，SHA 分别为 `f5899b8b0ceff2af6de0844b1e32fc605f430740cc761c8abbc3b24246debc00`、`626f574dbe6cc06492dcbfa7dea35109269730692f7125d3756dfa0f472e7729`。收取时点分别为 `2026-10-26T00:30:43.466797+00:00`、`2026-10-26T00:30:45.192247+00:00`。这些不是历史 PIT，也不证明网页自原发布日期从未修订。

## 唯一生产接口与白名单

新增 `packages/kernel/decision_hub_kernel/ports/pce_release.py`：

`parse_pce_release(body: bytes, *, source_url: str) -> PceRelease`

不可变 dataclass 保存明确的参考月、BEA release number、出版者声明的 UTC 发布时点、source URL、原字节 SHA，以及 Decimal 的 headline/core MoM/YoY 和明确 percent 单位。没有 known_at、共识、执行权限或已鉴真的 first-release 布尔值；仅调用者将来凭原 capture/attempt/版本证明其首次发布资格。

其他允许新增路径为 `tests/decision_product/test_pce_release_original.py`、上述具名 fixture 目录及本计划。`temp/pce-release-parser/` 仅保存测试/strict/Ruff 日志与 scope，不是生产依赖。不新增库、合同、UI、源连接器或 dispatcher。

## 解析裁决

1. 只接受官方 HTTPS BEA 标准 news URL；核对 URL、article about、唯一 PIO 标题、明确参考月、BEA 编号和唯一 embargo 标记。参考月来自标题，不用发布日期减一月。
2. 明确校验 weekday、EDT/EST 和 America/New_York 的真实时区/DST，再转 UTC；Next release、页面修改日期不替代本次发布时刻。
3. 分别读取明确标注 preceding month / same month one year ago 的两个价格段落。只读 PCE price index 及 excluding food and energy；收入、名义/实际支出、以前月份修订和季度/年率不能替代。
4. 原页面摘要表的当月 headline/core MoM 与正文必须一致；支持本次已实际核过的单列目标月表及显式多月列两种格式。缺表、重复/冲突、单位/月份/时区不明都具名 ValueError，不填零。明确 decrease 可负，明确数值零保留 Decimal 精度；没有数值的 unchanged 暂拒绝。
5. 本发布可同时讨论此前年度/月度修订，不将那些修订值收入四项当前参考月结果；仅有修订表而缺当前价格段落则拒绝。纯解析结果不能认证传输、数据库提交或历史 first-known。

## TDD 与完成边界

先写缺失解析器的真实 RED，再实现。原 HTML 正例覆盖两种实际表格式；受控内存转录单独标明，覆盖负数/显式零、跨年或延迟发布、缺字段、跨月、支出混用、重复/冲突值、修订替代、非 percent、错误官方 URL/编号/weekday/DST、过大或非 UTF-8 输入。测试不联网、不读数据库。

只跑该纯文件与必要原纯解析回归，逐一保留命令/实际终态；新源 ≤400 行、函数 ≤60 行，定向 strict/Ruff 零诊断，独立非作者复核后再与 Root 协调 exact commit。Main 不采用，不启动研究或 producer。

后续另片：新增 `application/event_scenario_pce_realization.py` 鉴真同次 RSS/被选公告、capture SHA/URL/clock、cutoff 和首次发布/修订身份，再在原 `event_scenario_realization.py` 精确分派。规则生成、情景 p/q、FOMC 阶段、NFP/GDP、真实事件/金融与长期验收全部保留，当前不实施。

## 本片实际结果（独审前冻结）

- 首轮 `red.log` 保留：超大 bytes 参数未给短 id，pytest 输出膨胀并出现两个临时路径错误；只给参数具名 id 后，`red-r2.log` 真正得到 31 FAIL/0.51s/exit1，全部为缺解析器。初版计划 SHA 为 `2396d6e9d262c8c5f788fc7864829caf8a53aaff9368550821ea0f4dce1dc83e`，原字节另存 `temp/pce-release-parser/plan-initial.md`。
- 新 parser 首 GREEN 31 PASS/0.40s。追加 Decimal 上下文负例得到 1 FAIL/0.31s，改用无舍入的直接 Decimal/`copy_negate`，不做乘法格式化。
- URL 尾换行、未来参考月两例真实 2 FAIL/6 PASS；UTC 跨年与出版者本地年一例真实 1 FAIL。最小修复拒绝原 URL 控制字符，按出版者本地年月核对身份，不从发布日推导参考月。
- 最终 `green-final.log`：41 PASS/0.36s/exit0；`ruff-final.log`：All checks passed/exit0；`strict-final.log`：2 files、0 error/0 warning、0.586s/exit0，strict 未关闭 unknown 类规则。Python 物理依赖为只读 Main `.venv`，被测新源码在 D 真路径。
- 生产 194 行、最大函数 30 行；新测试 214 行、最大函数 21 行。纯测试和 static check，没有 SQL、HTTP、模型或服务；唯一两次外部 HTTP 是此前已声明的官方格式原件新收取。未跑全库套件，避免把既有带 DB/付费/服务测试纳入本次纯解析范围。
- 非作者 peer、Root 接收及 exact commit 仍待完成；未采用 Main，未接 Actual，未形成任何事件/金融验收。

实际命令（cwd `D:/DecisionHub-legacy-incremental`）：

```powershell
& E:/project/study/codex/dsh/decision-hub/.venv/Scripts/python.exe -B -m pytest tests/decision_product/test_pce_release_original.py -q -p no:cacheprovider --tb=short
& E:/project/study/codex/dsh/decision-hub/.venv/Scripts/python.exe -B -m ruff check packages/kernel/decision_hub_kernel/ports/pce_release.py tests/decision_product/test_pce_release_original.py
& E:/project/study/codex/dsh/decision-hub/.venv/Scripts/python.exe -B -m pyright --project temp/pce-release-parser/pyrightconfig.json --outputjson
```


## 后续授权微片：原 Actual 入口的 PCE adapter（实施计划）

Root 于纯解析提交 `d00d3cd6174d8d05e7f2da096415c8f353858948` 后授权本片。Main 和已采用 51 路径保持冻结。Main 原 generic reader SHA `800772039a51f8d8f9d816f2327e5500b840dd360e37c0b0957fdcaa291e0cab`、CPI reader SHA `6b74b9ebfa01a59efe9d2932ec0713ae8a688231881621e8b72e4485fa5d7b7c`；D 两份均不存在。真实 Main 原字节与具名依赖 SHA 保存在 `temp/pce-actual-adapter/baseline/`、`main-d-baselines.json`，不把旧 D 包当 Main 克隆。

### 精确白名单与接口

1. 新 `application/event_scenario_pce_realization.py`：`read_pce_event_scenario_actual_inputs_in_session(session, *, plan, originals, cutoff_at, archive)`，返回原 `{realization, source_evidence}` 或 `None`；不写库、不联网。
2. D 新增物理 `application/event_scenario_realization.py`，从上述真实 Main 基线逐字承接，仅在原 dispatch 加 `bea_pce_release_document.v1` 的精确分支。原 CPI / numeric 正文和断言保持；不会补整份 D CPI reader。
3. 新 `tests/decision_product/test_event_scenario_pce_realization.py`，必要测试支持 `tests/decision_product/pce_realization_support.py`。使用私有临时 SQLite 的原 Main RawCaptureRecord/SourcePollAttemptRecord 与内容寻址 archive；只建必要表。支持显式从 D 真路径加载候选、其余依赖来自真实 Main，绝不改 `__file__` 或伪造 provenance。原 Main 两份测试逐字回归，不修改旧断言。
4. 可新增 `fixtures/sources/pce-actual-adapter/` 的明确受控 RSS 转录及说明；复用已冻结 PCE HTML 原件，不改纯 parser 或旧 11 路径包。原计划与 `temp/pce-actual-adapter/` 证明记录是剩余允许路径。

原 `EventScenarioRealizationV1` 已允许任意具名 metric/unit/reference_period，adapter 在已哈希的 observation-rule 原件正文中，并无要扩的 adapter enum；无需合同或 generated 变更。Main `perpetual_review_materials._event_source_rules` 仍只产 CPI 规则，PCE 规则生成/11-path agenda 接线属于下一片；本片需要上游已有已冻结/独审的明确 PCE observation-rule，不能自行授予 plan 权限。

### 语义与原件鉴真

- 新精确 adapter=`bea_pce_release_document.v1`，source=`bea-news`，transport version=`official-feed.v2`，RSS URL 为原 preset 的 `https://apps.bea.gov/rss/rss.xml`。冻结规则必须绑定 event_key/family=pce/stage=release、明确参考月、四个 headline/core MoM/YoY percent metrics；原 ref/hash 必须匹配。
- 同一次成功 SourcePollAttempt 下必须有唯一 RSS 与唯一被选 URL 公告 capture。原字节 SHA、body_ref、byte_count、version、HTTP/error 状态、snapshot/hash/parse_count、feed→article 和 started/completed/recorded/known≤cutoff 顺序都鉴真；RSS 的唯一对应条目与公告标题/参考月匹配。缺失时 pending，篡改/重复/冲突具名拒绝。
- 复用已提交纯 parser，公告标题的参考月和 embargo 发布时间必须与 frozen rule/event 匹配。`released_at` 是公告声明时点，`public_at` 是 RSS pubDate；只要求 released≤public≤真实收取，允许合法 RSS 晚到，不把 pubDate 或 scheduled_at 当本地 first-known。
- 返回真实 article received_at 与 attempt completed_at 作为 known_at。最早可回读且身份/数值一致的原观测可用；重复相同观测不抬新时间，截止前出现同身份不同数值则明确 unknown/conflict。证据注明 `first_retained_native_observation` 与 `global_first_release_status=not_established`，不制造全球首次发布认证门，也不认证缺失历史。
- 原 watch 先经 published bundle 核同 Run/owner/plan/review 来源，再用本 reader 产物和原固定 predicates 选支；本片不修改该权限或选择逻辑，不给共识、执行、收益或真实两事件验收加成功标签。

### TDD 与静态检查

先让完整新 PCE fixture 通过真实 Main 原 dispatcher 得到 unsupported RED，再写最小分支与 adapter。正例用已收真实 HTML + 明确受控 RSS/私有原模型 ledger，不冒真实 SourcePoll 或历史 PIT。覆盖晚到/重复稳定、同身份冲突、缺 pubDate/缺被选条目、跨月/族/阶段/单位、body/ref/hash/snapshot/各时钟/cutoff 篡改及无 SQL 写。旧 CPI/numeric 全部原断言回归。新源 ≤400 行、函数 ≤60 行，定向 strict/Ruff 零新增；若 Main 旧 reader 自身静态债存在，须实际基线对照披露，不借忽略新诊断伪绿。非作者复核后再精确提交 D，不采用 Main、不启动正式 API/研究/模型。


### Adapter 本片实际结果（最终候选，尚未提交/采用）

纯解析微片已先独立提交 D `d00d3cd6174d8d05e7f2da096415c8f353858948`、peer C0/I0/M0；本片只追加该计划，原 pure port/测试/4份原 fixture 均未改。

- 原 Main dispatcher 实际 RED：`dispatch-red.log` 1 FAIL/2.84s，精确 `event_actual_adapter_unsupported`。首候选 24 PASS/3.38s。
- 原通用 feed parser 会把无时区 pubDate 借用本机时区，且重复 pubDate 末值覆盖。`rss-clock-red-r2.log` 两例真实 2 FAIL/3.18s；只在 PCE adapter 校验原 XML 唯一、显式 aware 的时钟，保通用 feed/CPI 原实现。先前导入排序导致的测试 collection error 保留在 `rss-clock-red.log`，不当业务 RED。
- 同发布 URL/月/时刻但不同 BEA 编号、值相同的例子真实 1 FAIL/3.14s；在 source_evidence 保留 publisher_release_number/reference_period，并纳入冲突比较。peer 独立指出同点，已闭合。
- peer 另证原 parser 会跳过缺 title item 或覆盖重复 title。按两个精确原件负例获得 `raw-rss-identity-red.log` 2 FAIL/3.06s，再由 PCE adapter 先核唯一原始目标 item 及唯一直接 title/link/clock，避免格式 parser 的丢字段掩盖原文歧义。未改 Main/CPI parser。
- 最终 `combined-final.log`：56 PASS/3.95s/exit0，含新 PCE 43、原 Main CPI 7、numeric 6；两个原测试文件与 800772/6b74 原生产基线逐字不改。私有原模型只建内存 SQLite 两表；读取验证仅 SELECT，total_changes 前后相同，网络 connect 拒绝。真实 HTML + 受控 RSS/native ledger 不冒真实 SourcePoll/历史 PIT。
- `strict-final-r2.log`：新 adapter/test/support 共3文件 strict 0 error/0 warning/1.596s，未关闭 unknown 类规则。`ruff-final-r2.log`：含 generic 的4文件零诊断。
- generic 额外仅给两个既存 public reader 加真实 Session/JSON/aware datetime/RawArchive 参数及返回类型，避免旧无注解边界给新 typed adapter 引入未知参数。原 generic 的8函数在移除该类型注解和6行PCE分派后 AST 全同；CPI/numeric 运行正文未改。原 numeric pure parse 的90行函数是既有债；新改 read_actual 恰60行，new PCE module304行/最大函数39，其他新测试/支持均≤400/60。
- `generic-typing-delta-r2.json` 使用仅包含该 reader 的真实 Main 依赖静态视图，原186诊断→候选118，按rule+message新增0、消除68；旧债仍非零，不冒全后端严格绿。首次私有配置用了绝对 include，被 Pyright 忽略，意外扫描384文件；原输出全部保留，改为相对 include 后仅1文件的 r2 前后结果才是本片权威对照。静态视图不执行为产品，不改 __file__，不替换 Main 源。
- Main 9份具名基线后验 SHA 全同；无 Main 采用、真实 SourcePoll/事件选支/通知/模型/金融执行。本片只让原已鉴真的 frozen plan 可读取 PCE 原观测。PCE规则生产、11-path agenda、真实同Run业务与两族完整链仍待后片。

最终实现/证据列表见 `temp/pce-actual-adapter/scope-final.json`。Root 正持 D 文档 index 与 Main normal73226，本片不 stage/commit、不消费句柄；独立 peer 的最终 scope 复核后再协调精确 D 提交。
