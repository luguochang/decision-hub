# Q-010：多空方案、成本来源与预期收益边界

- 日期：2026-10-24，Asia/Shanghai；任务：T-204及后续审核/发布/PAPER。
- 状态：DECIDED，按用户自主推荐方案授权执行；不再次请求常规设计裁决。
- 依据：需求§3.3/4、架构PLAN、总表、诊断与T-201真实基率；T-203聚合不提供路径命中概率。

## 推荐决策

1. PLAN先用确定性Decimal程序生成两侧理论价格与含成本情景，不为已有统计再加模型调用。E为冻结1m参考收盘价（保留时点/原件）；a/b为匹配样本4h绝对终点收益q50/q90。long stop=E*(1-a)、target=E*(1+b)；short stop=E*(1+a)、target=E*(1-b)。这是版本化工程规则，不把终点分位称为止损/止盈首次触达分位。
2. 零间距、非正价格或无效几何时明确观望及重新研究条件，不补假波动floor。两侧都保存；up唯一最大倾向long，down唯一最大倾向short，neutral或同分观望；成本齐全、所选侧目标情景净值>0才具有可操作的理论方案。此判断不宣称策略正EV。
3. 使用每1 USDT入场名义金额比较，不代表真实仓位/杠杆。方向s=+1/-1，退出价X：gross=s*(X/E-1)；taker_cost=f_entry+f_exit*(X/E)，不是粗略恒定2*f。净情景=gross-taker_cost-signed_funding_estimate；给出止盈/止损价情景与适用持有时间假设。expected_value、stop_hit_probability、take_profit_hit_probability=None，方向三概率不能当路径命中概率加权出伪EV。
4. v3仅PAPER。费用采用显式版本化PAPER成本政策，初始入/出taker rate各0.0005；这是本项目的模拟成本假设，参考官方费用说明中的0.05%示例，不声称用户账户实际tier费率。政策须保留政策ID、版本、真实配置时点、来源URL和“PAPER成本政策，非账户实测费率”标签；允许后续显式配置，不把缺失账户费率默认为0。未来若使用实际账户费率，来源和适用条件必须单独冻结。
5. 增加公开funding-rate quote采集（独立于历史funding-rate-history），保留原始fundingRate/fundingTime/nextFundingTime、instrument、供应商ts和完整响应接收known_at。真实结算间隔按fundingTime与nextFundingTime差值，不硬编码8h。资金费是冻结时indicative rate在原参考名义金额及同周期延伸假设下的投影，正费率long支付/short收取；不得把历史realizedRate当未来确定成本。
6. 4h内下一真实结算时间晚于退出时点，可由时钟计算零次结算；缺报价不能填0。若把当前周期延伸到后续结算，明确projection假设。止盈/止损情景展示需说明其费用持有时钟假设，不假装预测触发时间。
7. 成本政策和报价必须在PREPARE前采集/配置，known_at严格早于as_of，独立不可变artifact+manifest冻结，恢复只核原件。不能把现在新取的费用/资金费挂到既有18:15冻结研究并回填时间；需要时创建新研究。现有已完成预测继续保留。
8. 最小结构化触发为时间<target_end且long stop<live_price<=entry / short entry<=live_price<stop；越过止损即失效或保护，未入场到期撤销，入场后target_end到期退出。事件/跨资产阈值在Phase4有真实来源再加，当前不编DXY点位。tick/lot/ctVal和实际成交归PAPER，不把理论价冒称可下单报价。
9. 缺成本输入明确FEATURE_NOT_FOUND并保留真实forecast；观望不能掩盖缺失输入而计合格。观望应有具体解除条件（补齐来源、新行情确认、有效价格间距或方向优势、净目标情景转正）。

## 可复核来源与验证

2026-10-24检索官方[Trading Fee Rules FAQ](https://www.okx.com/en-us/help/trading-fee-rules-faq)：费率依账户tier，示例不是用户实测率；[OKX API guide](https://my.okx.com/docs-v5/)的funding-rate字段定义说明当前报价为预估、周期应使用真实时间差。这里只把示例值作为显式PAPER政策，不擅称账户权限或实际收费已读取。

必须测试：两侧Decimal手算、外部精度独立、非恒定退出名义费、正/负资金费、边界结算时点/零次与未知区别、周期变化/原件身份/严格known_at、恢复不追新源、无几何假floor、观望解除条件、方向概率不作触达概率、所有数值及配置来源可回溯。实际集成统一由根进行，不额外重试或降低验收阈值。

## 下游原件核验接线

load_forecast_inputs新增显式expected_stage=PLAN访问，默认仍FORECAST，不接受其他阶段；两次权威检查仍真实读取当前研究，不伪造run.stage。TurnStore.verify_recorded只公开既有原件校验，recorded_namespace公开原有命名算法；PLAN加载器另核真实run、最新已完成FORECAST owner及父链、三槽全部原生成功输出，再复算聚合。StageContext.get_attempt继续限制当前stage，不放宽边界。

PLAN入口先把旧plan按canonical SHA去重保存至plan_history并清当前值，再读取原件和计算；恢复失败不留下旧方案冒充本轮成功，也不因重复接管无限追加同一归档。
