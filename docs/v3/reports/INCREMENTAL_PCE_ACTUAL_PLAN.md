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
