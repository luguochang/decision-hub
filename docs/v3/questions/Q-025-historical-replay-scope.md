# Q-025：历史回放的只读取证与语义范围

- 状态 DECIDED，2026-10-24。依据用户自主裁决授权、Q-019 隔离研发、Q-022 与 T-705 总表要求，根在 D:/DecisionHub-v3-development/replay 私有准备历史回放，不提前集成、部署或宣称阶段验收。
- T-705 详细任务卡缺失；范围按总表 replay_eval.py、批量历史 cassette、聚合指标，以及需求中至少30个真实失败录制全部通过补齐。生产源码仅新增 evaluation/replay_*.py 和对应测试，不改主链或既有录制协议，不新增依赖。
- AGENTS.md 对旧正式库默认禁止读取，允许任务要求的 mode=ro 查询。本任务明确限定根只读查询历史失败录制：SQLite mode=ro、query_only、逐Run索引查询、5秒进度截止、每Run只读事务；不构造旧 Store、不导入旧代码、不执行迁移、不改服务或源文件。所有提取原件写 D 盘独立证据目录，原始时间不修正。
- 206个失败行和113个带会话关联的 dsh-web 失败Run只是发现阶段候选。必须验证原始 payload_hash、失败Run、session/request/generation、任务与执行请求哈希、accepted/status/error 顺序和精确终态；缺失、损坏、重复和不匹配仍保留于登记集合，不能用一个 failed 状态行满足回放。
- 旧 research-transport-observation.v1 的原声明 request_correlated_unverified 必须保留。适配器可回放它完整记录的关联传输语义失败，不冒充已验证的原生会话来源或重跑旧程序内部根因；报告明确回放层级。仅有HTTP状态观察或无法完整绑定的记录不计为合格失败回放。最终是否达到30必须以已冻结原件与执行结果证明，尚未达到时如实保持未完成。
- 登记在执行之前冻结期望错误、适配器版本、顺序、原件与独立根取证catalog哈希；不使用每例自报 actual=true，不以合成攻击样本替代真实数。HTTP、原生会话和旧关联语义均只用固定离线适配器，无网络或模型兜底，不把回放失败改为研究成功。

## 登记前的来源核验结论

- 两份create-only只读提取catalog分别SHA `464cef924c9ad149441e4467811a9e22d98f1f93bddf7e96ce0a2de7053b4c2b` 和 `da75f2b012aa4b1aa634e61d01bdfba54099064ab869f7e7bdb72fe4f1945db9`。113候选及全部排除理由保留；68含error，完整 accepted→status+→error+ 的36例中7例含已有结果引用或终态冲突，严格无结果范围剩29例。此处均为来源候选，尚非适配器执行通过计数。
- 29例的6个context.rows均已补捕exact output_id/role/schema/raw SHA；独立复核逐例重算完整request、task.request、method.definition、pack.definition、compiled去自身哈希字段，以及实际prompt原文，匹配原声明。bundle/link投影哈希只按原声明绑定，不把未重算的投影说成重算；current_selection只有元数据，不证明底层市场来源或PIT。23例link为failed，6例仍idle/running；只有Run终态失败，不把后6例说成Host已失败。
- 同一失败运行可有不同阶段错误：29例中17例的原始错误向量变化，12例恒定。支持完整 accepted→status+→error+ 时事前固定每步sequence/transport cause/business error的完整向量并逐步比较，最后business error绑定原failed Run；不得把多个不同错误改成同一终码、删步或把每步算一个失败用例。尚未登记的初版“错误恒定”约束据此改为完整向量，源码与案例登记在正式评估前一起冻结。
- 另一个独立候选为已封存v4第4项实际公共输入失败，3个原始成功HTTP交互后1个ConnectError整体只计一次操作。可使用其已冻结4原件离线生成只读cassette索引；索引明确是派生元数据，不冒充原库字节。仍须完整来源核验、登记和回放通过，才能与29个不同旧Run合并计数，绝不因潜在数量刚到30提前宣称达标。
