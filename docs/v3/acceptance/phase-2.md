# Phase 2 技术验收

- 日期：2026-10-24 04:32，Asia/Shanghai。
- 执行/技术验收：Codex，依据用户自主继续授权、Q-008—016及独立复核。
- 结论：TECHNICALLY_VERIFIED_WITH_LIMITATIONS，可技术推进Phase3；各任务保持REVIEW，不代外部架构师ACCEPTED，不宣称全部产品已交付。

## 任务与实测

| 任务 | 结果与依据 |
|---|---|
| T-201 | 实际BTC/ETH全年小时原文、预热/成熟标签/波动状态/至少60匹配及Decimal统计；6e0f52a |
| T-202 | 冻结原件上的真实主观预测、完整原生intent/armed/baseline与停服Replay；74d018c |
| T-203 | 三独立会话、中位数归一化与总变差、跨原件绑定；3a22cd2 |
| T-204 | 事前PAPER政策和真实资金费报价、多空/观望及费用情景纯重算；eaf044d |
| T-205 | 真实独立审核退回1major+3minor，暂停EVIDENCE，不伪造发布；5edb828；Q-013修新契约而保旧v1 SHA |
| T-206 | 最新真实approve原件验证、稳定身份、不可变文件/SQL、CAS终态公开门、恢复；d29abc0 |
| T-207 | 中文自包含HTML、惰性完整JSON/原件/日志、严格验证与安全转义；f9dc472 |
| T-208 | 实际PC发起/受理/队列/进度与恢复，不重复付费；6685f23 |
| T-209 | 真报告路由/刷新/错误清理/原件/两导出；e9148a0，T-210补真实精度阅读修正 |
| T-210 | 正式runtime六阶段，修复后BTC/ETH/BTC连续3次实际完成、独立六条件核验、PC与双导出、停Host/API重启及Worker终态重开；reports/T-210.md |

静态全259个Python文件Ruff/format/Pyright strict零错，模块/函数满足400/60行。修复前整合全1217项通过271.21s；真实提前确认失败修复后，按影响面89项43.76s、根独立暂存拷贝整链/旧v1/新边界31项13.59s通过，未冒称修复后全量。PC54项、tsc/Vite与独立精度复核通过。证据位于E:/project/study/codex/_shared/temp/decision-hub-t210/。

## 实际完整研究与失败保留

新verification_id：market-e2e-20261023T201919888892Z。三请求均由实际PC逐次受理：

1. de117bf5-9baa-4b57-aab5-4434383f39a0，BTC，report-a48747c52f9c53e97bfa37a4e1ee92ea33cba1b5f9c1cc55d8edf732398c88e3。
2. 18037286-87e7-4764-8ba5-31f20c49596d，ETH，report-802ab8857c768216901f108fcc9b5472b61cf45de68353743b5199000034a617。
3. e58d255f-0cc6-4c7c-84a4-726945911200，BTC，report-56aa1b88da52428846af7cc0e0c3fcb3480061659c3a654576b9bf0f33ad55bb。

每份真实approve/PUBLISHED/DONE、257原件/5独立会话、253冻结输入。独立源库mode=ro反查所有来源与字节、close<=known<asof，20HTTP原raw及五native完整RPC/finalJSON/endproof重建；8784小时/722匹配基率、聚合与成本/方案重算一致，事实构造QualificationInput的issues为空。报告展示观望及完整解除条件，不把PAPER情景写成EV或实际账户成本。

旧verification market-e2e-20261023T195902757206Z保留两成功及第三输入失败adc46043-43c5-455f-be1f-6a1a86d015db；真实源提前confirm但known早于close，原始参考价校验正确拒绝，无run/模型。先原件→RED/GREEN→互审修复收取/完成时钟，再新序列，不篡改旧失败。实际19响应仍完整保留；portable回放不能凭空造新增latest响应，安全拒绝。旧提前观察仍在FS但不进入新冻结。

**总计6受理、5合格、1失败，83.33%；最近3次连续成功。** 25个已核逻辑模型轮次，未取得提供商金额，不填0。成功5样本P50=115.706562秒、P95 nearest-rank=117.635494秒，只描述小样本。完整时点、报告SHA和所有请求见reports/T-210-real-summary.json。

三份实际PC报告逐一可读并点击JSON/HTML下载。停止专用Host、真实停止重启拥有的API后，PC先清除旧成功并显示失败，再恢复同一持久报告；三份摘要/JSON/HTML均200、SHA不变、禁sqlite提取内嵌JSON和重渲染一致（browser-output/fixed-final-exports.json）。新Worker重开终态队列不重采/不认证/不调用模型，政策原字节不变、三报告仍可读（real-worker-restart.json）。没有假称本次杀过正在付费的真实中间轮次；孤立轮次恢复有独立合成native专项。

独立门槛审查未发现新增必须补的生产代码项；实际六条件、审核拦截、PC和三连有各自证据。上述证据齐备后批准技术推进Phase3。

## 保留的限制和后续

- 原diagnosis另要求五自然日、自动+手动合计≥90%；目前未验证。按最新总表/Q-016只技术过门，五日观察保留，可在最终14自然日中覆盖并单独核验。Worker消费手动PC请求不冒称定时自动触发。
- 本轮83.33%不满足90%，不从分母删掉失败，也不以新序列100%覆盖总体。阶段技术推进不等同最终连续14自然日六组合≥90%。
- 24h/72h尚未交付；真实事件族、条件提醒、PAPER成交与结算/恢复、四周评分、30真实失败回放、最终手册/交接仍有待完成。
- T-000旧完整存档8处权限例外继续跟踪；未改ACL、旧代码/旧库/旧服务。未推送或合并v3/main。

下一阶段按事前声明的独立期限统计和实际充分性推进，保留旧4h原件与提示词SHA。72h不能仅改Literal或把4h价格简单缩放；最低60匹配不降低，周末/事件/流动性未知必须明示。
