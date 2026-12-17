# 旧 PCE 日程包的当前 Main 最小迁移计划

2026-10-26。承接已提交的纯解析 `d00d3cd` 与 Actual reader `e238a975b727e91da3b5396a698d7d281395f335`。本片只准备/迁移 BEA PIO 日程到现有 agenda；不是 T03/T-403 完成，也不修改上一片冻结6文件/20proof。Main normal73226由Root唯一持有，本片不读取句柄、不修改Main源码/输出、不运行Main generator或业务。

## 已核来源与差异

原 ISO packet 为 `E:/project/study/codex/dsh/.worktrees/decision-hub-decision-settings-d2/artifacts/d2-event-family-sources/packet.json`，SHA `da059e10a20466a4ae777e09d066c2de568e33dc6ab9c4c2db476aeea7affa9c`。11份after仍逐字匹配原packet。Main三个既有生产文件仍等packet before，新BEA adapter尚不存在，可移植其具名delta。

但四份旧 generated/schema/manifest after不适用于当前Main：

| 相对路径 | 当前 Main SHA256（D当前四份相同） |
|---|---|
| `contracts/schemas/decision_product_v2.schema.yaml` | `cf63baaa80b0a991b823115a122b279101bf66885365f74035d51eab1b581b97` |
| `packages/contracts_py/decision_hub_contracts/generated/decision_product_v2.py` | `efe1deb72f136401dc428ff7e566562316acdc9a959e7139a4147638f4895b17` |
| `packages/contracts_ts/src/generated/r2.ts` | `5ecc45b0525ecec6987169ad135400225188bc865e0d5609e67091121e4b82f0` |
| `contracts/generated-manifest.yaml` | `60cad4d0690f395ae7a42e600c605eee5fb0c3aabb07e6f53c665524d800f684` |

D `presets.py` 为旧 `5cb12260…`，缺Main的CPI/macro/html、仍official-feed.v1和旧BEA RSS地址，不能拿它当Main基点或顺便整树升级。`official_schedule_original.py`、`perpetual_event_agenda.py`在D缺失。本片全部候选先放独立物理准备root，不覆盖D冻结依赖。

## 最小 schema 与版本语义

只在当前canonical JSON pointer `/$defs/event_agenda_entry_v1/properties/family/enum` 原 `[cpi,nfp,fomc]` 追加 `pce`。schema_version保持原 `event-agenda-snapshot.v1`，其余定义/字段/金融权限/TaskA V2和V6内容逐项保持。不能整体替换旧ISO的四份after。

现存Main Python base/TS semantics未另硬编码agenda family；仍将以实际再生的Python/TS schema解码验证，而非只看文本。manifest仅允许这一个schema digest变化；generated只允许该枚举及其真正依赖闭包变化，不删改其他已有exports/classes。

## 真实 generator 闭包与输出隔离

Main入口是 `tools/contract_codegen/__main__.py`（SHA `f34eb7863eed539431249b5876a40fc50781db4ba0bc76c116314644fc1ae6ec`）、`generate_ts.mjs`（`04f83bed3e78f9c8eb5aad1d6d7767b3a365eba7af7e97003ef1c4426166d7f0`）、`__init__.py`。两producer的ROOT均由真实物理文件位置导出，没有repository-root CLI。虽实核这三份D当前同Main，也不依赖这个假定。

在新的 `D:/DH-pce-agenda01` 保全具名Main三producer、Main `pyproject.toml`、manifest所列63份真实schema和必要当前contract运行base/TS semantics；逐份源/目标SHA相同。Main pyproject为 `d44cfe9b…`，与D配置不同，必须保留。repo无另一个custom-template目录，模板逻辑在原producer与既存安装依赖中。使用原Main `.venv`只读依赖（datamodel-code-generator0.75.1/PyYAML6.0.3/Ruff0.16.4），Node只读Main现有json-schema-to-zod2.8.1/yaml2.9.0；不安装/复制依赖。

只在该真实Droot加载其原producer，断言实际 `__file__` 与ROOT均指D，不改这两个值或maps。先单独再生当前V2 Python/r2 TS/manifest并与当前Main逐字对照；不匹配先定位工具/输入差异，不能篡改标准输出。再做单一schema delta并用相同原函数再生，输出/temp/cache/cwd全部显式在D，Main/D四冻结合同及producer前后SHA不变。全generate会再生其他Python合同，故优先沿原 `_generate_python(v2)`、`_generate_typescript`、`_schema_digests` 的现成窄入口，不扩大无关产物。不会执行physical Main generator，不fake __file__，不手改generated。

## 候选交付白名单

以下相对路径的afterimage先放独立准备root；未经Root安排不覆盖D既有冻结51依赖或采用Main：

1. `packages/source_adapters/official_feeds/bea_release.py`：PIO-only原ICS薄adapter。
2. `packages/source_adapters/official_feeds/presets.py`：基于真实当前Main，仅追加原BEA日程preset。
3. `packages/kernel/decision_hub_kernel/application/official_schedule_original.py`：原source/capture/vintage reader新增精确BEA类型。
4. `packages/kernel/decision_hub_kernel/application/perpetual_event_agenda.py`：仅新增PCE覆盖/条目与旧unavailable回放兼容。
5. 上表四份current canonical/generated/manifest：最小schema增量后原producer再生。
6. `tests/decision_product/test_event_family_sources.py`、必要新 `pce_agenda_main_support.py`：真实Main依赖与具名候选物理来源、原件/cutoff/旧回读测试。
7. `fixtures/sources/bea-schedule-20261023.ics`、`fed-calendar-20261023.html`：从旧sealed packet逐字保留，不冒本次新HTTP或历史PIT。
8. 本计划与 `Drepair/temp/pce-agenda-migration/` 的baseline/provenance/日志/scope。不同于Root/C的FOMC纯解析白名单。

## 必须先 RED 的兼容问题

旧ISO after把所有非exact条目的coverage改成date_only。真实Main的旧NFP日期型议程曾为available；直接套after会在v1 reader重新收集时变成date_only，触发 `agenda_original_changed`。先在原Main native capture/admission/vintage/archive私有fixture保存旧NFP/date-only agenda，再用原ISO after回读复现RED。最小修复只给PCE新分支正确date_only，保CPI/NFP/FOMC既有分支与旧摘要/coverage字节语义，不借迁移修历史状态。

其余测试：当前schema对PCE条目拒绝的RED→原再生后接纳；真实ICS只取国家PIO、不混GDP/州县收入；日期/时区/DST保持；无本窗事件no_upcoming；raw/hash/timestamp篡改拒绝；旧PCE unavailable在BEA未admitted的旧cutoff仍逐字重开；新poll不得倒改旧known_at。新源strict/Ruff零新增，原债分开记录；离线回放不计真实事件两族。

## 未解决但不在本片偷偷补齐的规则接缝

真实旧ICS的September2026 PIO有明确参考月和 `2026-10-29T12:30:00Z`，但URL为空，DESCRIPTION仅www.bea.gov；同批官方schedule HTML该行也无链接。因此agenda接通仍不自动提供已冻结的精确公告URL。e238的v1 Actual adapter可读已明确URL的frozen rule；后续自动规则需可审的原RSS唯一选文策略或其他官方URL来源。不能把推算slug当已捕获事实，不为填缺口翻global-first/financial flags，不修改已冻结e238。

共识、前值/修订、专用PCE情景p/q、事件真实业务链和金融/14天/四周资格继续待办。FOMC、NFP、CPI、GDP覆盖不删减；PIO过滤器本身不代表GDP已接通。


## 已完成的隔离准备与首 RED/GREEN

- 从原packet的真实隔离采集 `live-source-proof.json` 保存完整agenda原件（SHA `2eef6924ad6e93220260b275ef1cda670abf0a119ccb5ba7b493c6fa6215f032`，Run0/model0）。当前Main原model真实拒绝 `entries.0.family`，1 FAIL/2.41s；没有手填partial正例。
- 新物理 `D:/DH-pce-agenda01` 已保全78个具名当前Main输入（含63schema），每份源/目标SHA全等；原producer通过真实D __file__/ROOT执行，仅D cwd/temp/cache/输出，没有Root/文件身份替换。原Main/D八合同和78个Main具名输入前后均同。
- 原窄producer先真实再生当前V2 Python/r2 TS/manifest，三个输出与Main逐字同；baseline exit0，receipt `baseline.result.json` SHA `599e9f37f539107f7e2cfe809913a048f59d52709ecf7d38316722deb1863fc4`。然后只改单一canonical枚举，再用同原producer生成四候选；generate exit0，receipt SHA `7683625b9e8fb8047fd332f570b4e212a471635980fb391578fdc43f992868f5`。它们是私有合同生成结果，绝非normal/install/业务回执。
- 使用真实private base __file__读取private canonical后，同完整agenda schema GREEN 1 PASS/2.38s；当前Main旧model不变。Python除EventAgendaEntryV1外原类AST不变；TS出口集合相同、变化只由该enum传导；manifest仅该schema digest变，细表在 `generated-preservation.json`。尚未迁移生产接线或证明NFP回放修复，不冒日程闭环。

## Root 已裁决的后继 prospective 规则（另片）

agenda完成后须有可落地的事前规则入口；不要求事前观察尚未发布的article URL。显式新增rule/adapter版本，冻结官方BEA RSS源、官方calendar明确参考月/发布时间、精确标题/单位metric集合及官方域/路径选择策略；Actual时才从同次原RSS唯一item读取实际URL，再鉴真article。它是事前声明selector，不是已观察未来URL。多匹配、参考月变化或修订冲突保持unknown。旧e238 exact-URL v1保持原义、不改写，不猜slug当已捕获事实，不新增第二事实库或全局研究前置门。本片不提前实现此后继版本。


## 本轮封存结果与明确限制

本轮按Root要求停止在隔离候选，不再测试、扩展、采用Main或提交这份候选。新scope为 `temp/pce-agenda-migration/scope-final.json`；它supersedes初步 `codegen-prepared-scope.json`，后者保存原样，尤其其旧测试helper哈希不再代表最终版本。计划前文首GREEN段是当时阶段记录，以下才是本轮最终状态。

最终白名单为14个映射路径：旧11path的当前Main迁移afterimage，另加测试support、具名受控NFP日期fixture、本新计划。13份源码/合同/测试/fixture实际保存在 `D:/DH-pce-agenda01`，没有覆盖D既有51依赖或Main；计划仅在D文档路径。旧真实BEA/Fed原件逐字保留，新增NFP fixture明确controlled-not-downloaded。

- 当前model拒绝真实隔离PCE agenda：1FAIL；私有真实base/generated接纳同完整原件：1PASS。原producer baseline三个输出逐字等当前Main，再生仅追加PCE family；TS实际schema同样拒旧/接新，未跑UI或GUI。
- 旧ISO生产after破坏原NFP日期型议程重开：`legacy-nfp-red-r2.log` 1FAIL。最终最小分支只使PCE非exact时date_only，保Main既有FOMC date_only与CPI/NFP available语义；`legacy-nfp-green.log` 1PASS。
- 最终 `candidate-calendar-final.log`：9PASS/11.71s。旧6测试函数AST逐项同，新增3项覆盖旧NFP保存/重开、后来BEA poll不能改旧cutoff、原其他preset manifest逐项同。完整原件均经原poll/admission/RawCapture/SourcePoll/archive；私有memory数据库只创建8相关表，未创建Run，不作实际两族或研究验收。
- 新BEA adapter和新support：strict2files/0error、Ruff2files/0。既有3份遗留无类型生产及旧测试主体未宣称全strict或全项目绿；未为消除旧债改写其逻辑。未运行完整suite、normal、服务、模型或外部HTTP。
- `final-preservation.json`：78个Main generator/input、11path Main基线的存在状态/字节、前片e238的6文件+20proof仍全同；当前合同129个Python类仅EventAgendaEntryV1变化，TS1351exports集合不变，仅两个agenda schema依赖块变化，manifest只一个digest变。

非作者peer本轮尚未完成，Root要求封包即停。故此候选仅具备离线作者验证，不能宣称已签收、已提交、已采用Main或可真实业务执行。后续peer/采用另行安排，PCE不成为当前ETH4h研究主线前置。C的新FOMC policy纯port虽已提交，本片未接入，旧无policy的date_only语义保持。
