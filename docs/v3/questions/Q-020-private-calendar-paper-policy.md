# Q-020：私有后续任务、时区数据和 PAPER 执行政策

- 2026-10-24，DECIDED；依据用户自主处理不合理文档与连续推进的授权。
- Q-019 的正式阶段依赖和 T-303 冻结不变。一个私有任务完成范围验证及独立 C0/I0 复核后，可先设计其后继；实施须根核定范围，仍不得先集成、部署或标记正式验收。根统一 Git 与迁移；后台基线未结束时不修改其正在验证的源。

## 真实日历与时区

1. T-401 私有实现已保存为 events 工作区提交 `1e0b7a3`，73项专项、最终安全15项、独立数据31项和安全10项通过，显式 strict/Ruff 零错。真实 Trading Economics 凭据、指标注册和事前共识覆盖仍未知，不能以软件完成替代实际接通。
2. 根一次抓取 Fed 2026年10月日历及 BEA 全日历均200，BLS 2026年11月403；原始压缩字节、头、UTC接收时钟和严格 HTTP Replay 保存在 `D:/DecisionHub-v3-development/evidence/official-calendars/6dc2a72a-4a45-4aa5-a3f3-bbea8d2a1507`。403不当空日历，不重试绕过。后续 T-402 必须区分 FOMC 声明/发布会、GDP 预估/修订、各核心与同比/月环指标及参考期；原件与明确版本化的来源时区政策共同确定时间，不能假称页面本身含 UTC。
3. Windows 当前 `ZoneInfo('America/New_York')` 实际失败，标准库没有可用 IANA 数据；[Python 官方文档](https://docs.python.org/3.12/library/zoneinfo.html)建议跨平台声明 tzdata。因此对“不新增依赖”采用一项必要数据依赖特例：固定 [tzdata 2026.5](https://pypi.org/project/tzdata/2026.5/)，轮子 SHA256 `b683bd1b6659ddcd810ff02ad09ba821d4bf1065072805063eb35c49617905ac`。PyPI 元数据和下载已录制/Replay；仅展开到 D 私有目录，未安装或更改冻结 E 环境。正式集成时再统一锁依赖。
4. 私有测试 `PYTHONTZPATH=D:/DecisionHub-v3-development/dependencies/tzdata-2026.5/tzdata/zoneinfo`；纽约 TZif SHA256 `d7f2206b3a45989fc9ad63d558922532fa7352280d5f87176bf1db79cb1d1fa9`。已核10/28 14:00当地为18:00UTC、11/6 08:30为13:30UTC。来源时区和 tzdb 版本/原件哈希须入证明，不静默浮动系统规则；歧义/不存在的本地时刻及缺数据显式拒绝，不硬编码固定时差。

## T-602 私有设计裁决

5. 采用 `D:/DecisionHub-v3-development/temp/t602/design.md` 的完整1m bar纸成交政策：market首个全区间完成bar的close；limit按真实open/区间内limit的明确政策；stop/TP先记录触发，再由后续完整bar市价模拟成交。不跳首个可用bar找好价，不把OHLC当交易所成交/队列/深度证明，不造部分流动性。原件缺口等待或显式缺失。
6. 根一次采得两只真实 instruments 和 [OKX 官方合约单位说明](https://www.okx.com/en-us/help/how-can-i-do-derivatives-trading-with-the-jupyter-notebook)，3份200及严格Replay在 `D:/DecisionHub-v3-development/evidence/okx-instruments/f9d31dbd-87a9-4f24-9037-de936df3413b`。当前两只均USDT linear/live、ctMult=1，BTC ctVal=0.01 BTC/tick=0.1，ETH ctVal=0.1 ETH/tick=0.01，lot=min=0.01张；这些是本次观察，正式执行仍重核当时原件。首版仅支持明确 ctMult=1 和对应base币，其他乘数/缺值拒绝，不默认1。数量必须显式标张数，再转base；tick/lot不合规拒绝，不擅自取整。
7. 金额派生统一Decimal50和同一计算函数、保留原字符串；保证金按同一 `qty*entry/leverage` 验证，不以逆乘精确相等或epsilon处理循环小数。分笔保留quote cost basis/lot，不以展示均价重建PnL；显示舍入不能改账。T-602 fill/fee/已实现PnL/持仓/reserve/订单同事务，T-605只归档和追加实际资金费，不再次扣同笔费用。
8. 首版实际PAPER仅1x全额保证金、数量必须显式，订单及既有持仓/费用保留的合计不能超过可用权益；不足不缩量或加杠杆。费率必须引用事前配置的PAPER政策，不伪称账户实测。T-604同bar双触碰采用事前固定stop-first并标明ambiguous保守模拟，reduce-only不双平、不反向穿仓。
9. 仅真实PUBLISHED/DONE、同侧、未过期、非watch且明确确认的计划才能下PAPER单。任何实盘接口、实际资金交易、旧服务/库操作均不在范围。所有私有合成验证不计正式>=10笔，不代替真实事件链、退出、重启与账务对账。

此决策不降低60例、14自然日、4周评分或其它最终门槛。长期目标继续 ACTIVE。
