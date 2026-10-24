# 已保存报告的动作比较投影 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement the approved slice task-by-task. 当前仅设计；未经根授权不复制基线、不写产品、不运行检查。

**Goal:** 原报告页直接显示同 Run、同已鉴真版本实际发表时保存的动作比较与入选方案，原 JSON/HTML 阅读副本携带同一投影。
**Architecture:** 沿原 saved-report 的一个 BEGIN/同 session/owner gate，复用已有命令和冻结原件认证，只增加小型历史投影；原页面内增加纯展示。没有 publisher command 则未知，已有但损坏则保持拒绝。
**Tech Stack:** 原 Python/SQLAlchemy、React/TypeScript/Zod 与已有 generated contracts；无新依赖、迁移、端点、导航或渲染器。
**Spec:** 根本次授权 + `saved-report-comparison-projection-review.md`；准确 Main/D SHA 与现状见相邻 `saved-action-projection-source-pins.json`（SHA fcc97aa2cf603f46ba02db2be04290942c9c9544fdaea0f788fbbb4128d8041b）。

## 不变量与必要接缝

- `source_json/artifact_json` 及两 SHA 一字不改；`published_at` 仍是研究报告发表时间。动作另标 `action_publication.accepted_at`，直接来自已校验 StoredCommandReceipt，不能取 reader 的 updated_at、read_at 或倒填报告时间。
- 固定 command 为 `get_command(PUBLISHER, 'publish_'+canonical_hash([run_id, admission.opportunity_id]))`；现有 repo:1055–1110 核 wire/hash/row 身份，不用最新 head/current Advice/settings selection。
- **确有一个小型旧接缝修改必要**：advice_query:294–429 先完成固定原件核验，430–459 又读取当前 monitor/event。公开 reader:462–482 新增 keyword `frozen_only=False`，透传给 `_published`；仅 True 在固定认证/response.update 后、monitor/event imports 前返回固定字段与已核 `derivation`。默认 False 保全部原行为和输出。新 projection 不能直接消费今天的 status/updated_at/event_scenario_plan，也不能省略原 frozen_read 的历史 settings/ledger/archive 鉴真。
- 保存 reader 继续原 owner/run/artifact/source 校验；保留 admission_ref，将已核 packet binding/primary synthesis 传给新 helper。同 session 查一次固定 command；没有 -> unavailable，有但坏 -> 沿 ValueError/409 完整性拒绝。禁止 catch 后当没发表。
- 新 helper 额外逐项连上 `derivation.admission_ref/mapped_original/provider_original/native_synthesis_ref` 与该报告已核 packet、admission；v3 的 native_synthesis_ref 指 primary_v2 的规范内容 ref，不能误与 outer v3 ref 相等。comparison→revision 候选映射、snapshot/ref/hash/target/cost 仍由原 reader 完整校验，再校报告 owner/run/版本/期限一致。原币值/概率/候选顺序不重算。
- `report.published_at <= command.accepted_at <= read_at`，动作可能晚于正文，必须分别展示；不把事后新动作原件伪装为当时正文的一部分。只有动作发表时持久原文，不含当前条件处置或账户余额更新。
- 原 financial_qualified/execution_authorized 均 literal false；unqualified、research_trial、账户可行性/执行张数未知保持。只读增量不赋执行许可，不把净盈利概率当成交概率。

## DTO 与公共接口（根审后的建议值）

Top-level `perpetual-saved-report.v1` 加 `action_publication`，不改已持久 source/artifact schema。新后端每次明确给以下二分支；旧阅读副本没有该字段时前端只显示“此副本未附方案比较”，不假称后端不存在命令。

- `status:'unavailable', schema_version:'perpetual-saved-action.v1', reason_code:'action_publication_not_saved'`，仅真实缺 command。
- `status:'available', schema_version:'perpetual-saved-action.v1'`：`binding:{owner_id,run_id,artifact_id,report_synthesis_ref,admission_ref}`、`accepted_at`、完整已验 `command_receipt`、`snapshot`、`revision`、`comparison`、`target`、`cost_assumptions`/`cost_assumptions_ref`、`derivation`，两许可 flags 为 false。只复制这些固定原文/既有 typed wire，不包 SQL/代码/密钥/session 全封包。

Python 新公共 helper：`read_saved_perpetual_action_in_session(session, *, run, admission, admission_ref, report_binding, report_synthesis, report_published_at, read_at) -> dict`。内部查命令→原 frozen reader→同报告绑定→投影，拆为 ≤60 行函数；不新建 transaction/prepare/writer。
TypeScript 新 helper 导出 `savedActionSchema`、`type SavedPerpetualAction`、`checkSavedPerpetualAction(action, context): Promise<void>`；用 generated snapshot/revision/comparison/target/source-ref schema 与现 canonical/hash 核自带 seals、ref/body、报告身份、期限、receipt accepted_at/selected mapping。不得把 client hash 自洽解释成新的 issuer 权限。
纯组件：`SavedPerpetualAction({value, researchPublishedAt})`，value 为已校验 available/unavailable/旧缺字段；无 fetch/settings/current 状态请求。

## 精确建议 scope 与预算

路径均相对真实 Main/D repair 根；Main 当前冻结，实施前由根按 SHA 复制缺失基线，不能假定 D 为完整后端。

| 路径 | Main/D 当前 | 建议变更与预算 |
|---|---|---|
| packages/kernel/decision_hub_kernel/application/perpetual_saved_report.py | Main3911a51d…e60e，236行；D缺 | 原 session 追加 helper 一处调用/DTO字段，目标<260行；旧 read88/definitions96行既存，不顺手重排 |
| packages/kernel/decision_hub_kernel/application/perpetual_advice_query.py | 两边d3a3faee…dcb5，482行 | 唯一 frozen_only 参数/固定认证后早退；旧 _published166行既存例外，只做少量行级差分，不另拆整个 reader |
| packages/kernel/decision_hub_kernel/application/perpetual_saved_action.py | 两边缺 | 新 projection <180行，每函数≤60；无 raw 原件 writer |
| apps/decision-desk/src/api/perpetualSavedReport.ts | 两边2d2d3516…a6324，147行 | 引入 optional 新 transport 字段、验证调用；<175行 |
| apps/decision-desk/src/api/perpetualSavedAction.ts | 两边缺 | 新局部 schema/检查 <220行，每函数≤60；不改 generated r2 |
| apps/decision-desk/src/product/PerpetualSavedReport.tsx | 两边5ec03686…3a7ff，209行 | 只将一刀切未知段换纯组件；保原候选 details/导航/正文/导出 section；<220行 |
| apps/decision-desk/src/product/PerpetualSavedAction.tsx | 两边缺 | 新原风格 table/details <100行，每函数≤60；无新CSS |
| tests/decision_product/test_perpetual_saved_action.py | 两边缺 | 新后端定向 tests，≤300行，复用现有 lawful native 临时案例；若共享setup挤不下先报根，不吞断言 |
| apps/decision-desk/src/product/PerpetualSavedAction.test.tsx | 两边缺 | 新 API/页面/导出边界 tests，≤300行；纯 UI controlled wire 明标，不冒实际 Provider |

`perpetualReportExport.ts`（两边 afb04259…234e8，67行）只读：JSON:39–42 本来保存整个 report；HTML:45–55 clone 原 section 并附同 JSON。组件放原 section 内，两种导出自然包含相同投影，无另造 renderer。原 SavedReport354行测试与164行导出测试保持全部原断言，只作为影响回归，不增加到旧大文件。

## 8 个关键测试与有限实施顺序

1. **真实临时发表正例**：沿现 `build_perpetual_native_graph_case`/`assert_actual_report_then_unique_perpetual_action` 同 cohort，不 mock trusted readers。读取新投影，和真实 command/revision/comparison/target/cost 原文精确相等；报告时间与 accepted_at 分别准确；旧 source/artifact bytes/hash、两 false 不变；SQL 无 INSERT/UPDATE/DELETE/REPLACE。fixture 输出只允许 tmp_path/D。
2. **缺 vs 坏**：无确定 command -> unavailable；command存在而comparison缺/错hash/foreign run/version/receipt坏，参数化均拒绝，不回退candidate摘要。保原 owner403，完整性409。
3. **历史读隔离**：时钟越过 target/valid_until、后来 current setting/condition/event 改变，固定比较不消失也不变成当前许可；monitor/event/current settings API 用 fail-on-call 验证 frozen 分支完全不调用，历史绑定原件仍实际核验。
4. **精确绑定**：旧同 Run packet/mapped/provider/admission 或 primary_v2 ref 不符、24/72h目标错、accepted_at早于报告/晚于read均拒绝；合法 v2/v3/三期限不因 current 状态变化而错拒。
5. **前端传输负例**：schema/hash/ref、receipt时间、跨owner/run/artifact/horizon/selected候选映射、false→true，参数化均在展示/下载前拒绝；不做生成概率或 server-success mock。
6. **未知旧兼容**：旧 DTO 缺字段与新 unavailable 都无排序/数字/首选 table；保原未知提示及候选 details，原 V1 not-applicable fallback/身份变化行为不变。
7. **业务显示**：available 显示原三个比较结果、条件盈利/持平/亏损概率、单位净收益、原入选、成本与未知限制、两个独立时间；金额字符串原精度可核，不用 Number 重算金融值。标题“发表时入选方案”，绝不“当前可执行”。
8. **一份数据两种导出**：同已校验 available DTO 的 JSON 保完整 action_publication；现 HTML clone 显示同 table/两个时间，并内嵌完全相同 reading JSON；外部文本转义、owner/read generation变化拒下载。非 audit bundle，两个 false 原样。

- [ ] 根批准此小 scope 后，先原基线/具名 fixture pins；只补缺失 D 文件的精确来源，不碰 Main 正在构建。
- [ ] 写上列定向 RED，保存实际失败类别，缺 partial-D 依赖不能冒产品 RED。
- [ ] 实施先 backend 历史分支+projection，再 schema/pure component；保原 reader/页面其他 AST，未知不默认补值。
- [ ] 同 runner GREEN；Python new helper/test strict 与定向 Ruff，旧 advice/query 类型债务同配置前后比较；前端原 strict 不降，资源队列由根安排。旧 saved report/advice/export 原用例作有限影响回归，不重跑无变更全556。
- [ ] 非作者只读 peer 后根精确提交/本地采纳；任何 Main 正常 build/新 receipt/Host/浏览器资格由根另行授权。当前无实现、无新测试通过声明。

## Review Focus

重点是五类：命令缺失与损坏被混同（2）；同 Run 旧版本/跨版本包误连（4/5）；晚到 monitor/current 状态污染历史（3）；研究发表与动作发表时点混同（1/4/7）；JSON/HTML不同或危险文本（8）。来源缺口只保持未知，不藉此追加完整后台 auditbundle 或动作 writer。
