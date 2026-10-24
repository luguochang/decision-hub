# Q-026：严格PAPER减仓后的负现金须如实结算

- 状态 DECIDED，2026-10-24；依据用户自主裁决及Q-019/Q-022。适用范围仅隔离PAPER，不是实际金融交易、借贷或券商清算模拟。
- T-604只读诊断在新临时Store、明确synthetic行情/合约与完整原生录制发布中复现：10000初始资金，short 90 base @100、entry fee4.5；已确认的严格reduce退出遇合法完整bar250后，应实记gross -13500与exit fee11.25，最终wallet -3515.75。原execution_accounting.budgets投影available<0即拒绝，退出单rejected，零exit fill且90 base仍open。保留D:/DecisionHub-v3-development/evidence/t604-gap/原始RED与诊断。
- 已定位现有账户、流水与持仓模型本来接受signed cash/realized，未有schema或账本格式阻断。不能用锁住持仓来阻止亏损事实入账，也不能造补钱、保险兑付、清算价、缩量或假closed。
- 推荐裁决：仅对已核真实所有权、position版本、lot/数量、instrument与最终tick的reduce_only，允许实际realized-fee使PAPER wallet/equity/available为负。仍精确释放退出量FIFO成本、去掉退出旧mark未实现盈亏，保留其他持仓和订单reserve；新entry的原资金门不变，不提供授信或新杠杆。负值必须原样可读、重启可恢复，不能把退出完成说成有盈利或有偿付能力。
- 授权最小改动D:/DecisionHub-v3-development/paper下order_transactions.py::_risk、execution_accounting.py::budgets与新test_reduce_gap.py。先留真实RED，覆盖gap发生在确认前/后、精确负现金/净值、其他reserve、closed重启与新entry不足仍拒绝，完成影响检查及非作者复核后由根私有提交。当前不提前声称复核或正式验收已过。
- T-604完整保护的单slot、授权、下一完整bar、未知ACK只对账、独立exit有效期及T-605真实资金费仍是后续工作。本次合成测试不计实际十笔，不涉及E正式源或数据/旧系统/实际下单。

## 实施与独立复核补记

- 已私有提交 `05e5ba7656da116dc8c91a6886b8a1a7f65883a3`，严格仅上述3路径。2个原始RED后，22项资金/归属/并发/Decimal影响测试通过；独立2项覆盖部分退出、旧超量承诺、负权益后新entry仍拒、closed重启与幂等，C0/I0。根fresh strict/Ruff/format/40060/LF及staged字节SHA通过。
- 证据见 `docs/v3/reports/T-604-private-prerequisite.json`。这是隔离技术层关闭，不是T-604完整验收或实际十笔记录；未改E正式Python/数据/服务。
