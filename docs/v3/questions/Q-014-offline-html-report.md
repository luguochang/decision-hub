# Q-014：离线HTML报告

- 日期：2026-10-24；状态：DECIDED，用户自主授权；任务T-207，同Phase与T-206独立渲染模块并行。
- 已稳定输入：ResearchSnapshot、StoredReport、ReportView。PUBLISH/终态/读取门禁由T-206负责，不以HTML存在替代发布或合格。

## 契约

1. JSON快照到单文件HTML，不新增依赖。render_report(StoredReport)->str用于API；render_snapshot(ResearchSnapshot)->str用于无DB离线转换。先严格核输入/approve/计划/证据一致性；旧v1与新v2按实际契约读取，不重新计算概率或价格。
2. 首屏中文业务：资产/期限、研究与目标时点（Asia/Shanghai显示、UTC审计）、方向/三概率/观望条件、参考价与理论PAPER标签、核心理由。随后多空方案、成本/资金费假设、触发/失效、关键证据和反证、独立审核；审计原件/完整JSON折叠。
3. 固定Decimal字符串以确定规则显示，完整原文仍可查；显示取舍不伪称tick/lot可成交，不补EV、触价概率、账户费率、滑点或行情。保留未校准/PAPER/非实际净收益说明。仅selected_side为候选、watch两侧不激活。
4. 内联CSS，无外部JS/字体/CDN依赖。所有模型/外部文本用HTML转义；来源链接仅允许有效http/https，禁止javascript/data等。若嵌入完整JSON，以惰性application/json数据或转义pre保存，必须逃逸关闭标签，不能执行原件中的脚本。
5. HTML含完整自包含JSON快照，离线无需DB或网络可读业务和审计；不伪造快照捕获阶段为DONE。API GET /api/v3/reports/{id}/html复用公开terminal gate并attachment下载，未终态/损坏不提供伪成功。
6. 本地测试业务字段/概率原文与观望、费用标签、时点、引用、恶意文本/URL、脱库渲染与坏快照/未approve拒绝；实际浏览器离线验证单独记录。真实批准研究与PC整体验收由后续T-210统一，不为该渲染任务重复付费。
