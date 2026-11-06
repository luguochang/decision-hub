# 首轮收窄：保护声明完整性准备校验

状态：Root已决定的首轮范围，D-only设计，尚未实现。它优先于同目录DESIGN.md/IMPLEMENTATION_PLAN.md中的完整候选；完整候选及其hash保持不动，只作为可选后续设计，不作为本轮必须完成项。不增加builder评审轮次。

## 本轮结果

在新冻结策略启用的普通open候选进入付费reviewer前，确定性指出“声明缺字段、类型错误、跨候选或无法解析已有引用”，使这些输入reviewer调用数为0。结构完整只表示作者提交齐全，绝不显示“参考价真实/新鲜、距离经济有效、数学正确或金融合格”。

本轮不做通用多price原件decoder、TS/Python BigInt定价/舍入比较、统一年龄policy、新API投影版本或新价格引擎。不自动取得报价、生成任何数值，不放宽来源/时钟/approved/finalize/closingreserve/执行门。

## 沿用已经核实的冻结与兼容链

只在新admission的既有policies中新增prepare_protection_policy条目，沿现有{body,ref}形态；body.schema_version拟为perpetual-protection-prepare-policy.v1，包含scope=ordinary_open、declaration_codec、instrument_id/instrument_ref、task_target_ref、permitted_reference_price_types。类型许可由冻结Task目标/合约及Root明示策略决定，不从trade_1m字符串推导全市场只能trade。不设置系统年龄默认值。

真实身份链：perpetual_research_binding.py _read:169验证整admission，_save:187拒冲突，bind_task_in_session:875保存(admission_ref,original_task_hash)，read_perpetual_research_binding_in_session:954/978–989验证该对身份，1029透传policies；现有review_materials中policies已属SERVER_ROLES。策略影响policies body/source hash和admission_ref，不假称会改变只哈希ResearchSessionRequest的original_task_hash。不新增outer admission版本，不新增旧顶层DTO字段。

新策略不能靠模型不写声明、删除catalog策略或传false来opt-out；必须先通过服务端既有冻结绑定验证，再读policy。旧Task原policies无该条目完全走旧路。旧prepare和新Task自身的历史replay使用该Task原catalog及真实call.time，不用Date.now/当前配置，不联网、不重写statement/hash。旧无policy的原字节/归一化包/哈希保持不变。

## 首轮typed声明（以下均为拟新增内层字段）

沿现有decision-model-assumption.v1；role=exit_policy，candidate.exit_ref指向该本地声明；statement是严格canonical JSON，schema_version=perpetual-protection-declaration.v1，保留8000字符上限。no_change/hold不要求这个codec，既有审查仍然保留。事件金融计划继续typed event_plan，本轮最多触及primary_draft普通open。

| 字段 | 首轮仅检查 |
| --- | --- |
| candidate_id/instrument_id/instrument_ref | 类型齐全，精确对应候选及冻结Task/context/合约引用 |
| reference.price_type | 声明类型为冻结许可集合内已知值；不声称已核实际报价类型 |
| reference.evidence_ref | 精确ref/hash可在已认证catalog已有source_ref/original_ref中解析，无歧义；trace-only ref不能冒充已有Evidence |
| reference.value | 作者提供的正十进制文本，非null；不与原件价格比较 |
| reference.provider_observed_at/received_at | 作者填写的原始时点，合法既有UTC格式、非null；本门不证明它们等于原件或时钟顺序正确 |
| reference.declared_max_age_seconds/age_rationale | 作者正整数年龄声明与非空理由；研究假设，仍待独审；不是600秒系统默认或来源权威 |
| stop_loss/take_profit | 非null正十进制文本；不计算方向、距离、tick或floor/ceil |
| distances.stop_loss_fraction/take_profit_fraction | 非null十进制比例文本，沿既有数值字面量边界检查；不判断经济合理性 |
| distances.rationale/basis_refs | 非空理由，至少一个可解析已有原件引用，全部被外层assumption.evidence_refs覆盖；不证明依据充分 |
| narrative | 保留作者时间退出/失效/适用正文；不做NLP判断 |

拒绝未知键、重复JSON键、非canonical、非有限/指数数值等错误字面量、错误类型、超长statement、跨候选声明。所有内层ref都须在外层evidence_refs且可按现有catalog解析，不引入新引用权限。引用存在不等于引用内容支持论点；这仍交给来源门和独审。

## 接缝与错误面

新增一个小TS模块负责严格statement解码和完整性/绑定检查，复用既有canonicalJson、Decimal字面量schema、引用可用集。prepare入口在原schema/冻结绑定验证后、原准备成功回执及reviewer之前调用。只读返回带candidate_id、外层statement位置、内层field路径和可读缺项的既有tool/Zod错误；不增加任何付费调用、不改预算、不自动补证。校验不得对draft做规范化写回。

首轮错误族限declaration_missing/invalid、field_missing/type_invalid、candidate_or_instrument_mismatch、reference_unavailable/ambiguous、distance_basis_missing、policy_unbound/unsupported。时间和价格真值错误码不由本轮新增检查产生。

模型可在同Task原预算和cutoff内修稿/自行请求已授权材料；结构通过后仍走原独立审查，真实needs_revision/rejected原样保留，最终只按原approved handle finalize。

## 页面与阅读

原研究进度工具回执能读到候选、缺项和字段位置即可；不新增固定错误API投影，不改原首页失败保留/首因。后续收尾错误不覆盖已有真实原始回执；缺记录不伪造通过。

已保存报告对recognized新codec提供纯只读可读格式化：参考类型/作者值、作者原始时点、SL/TP、距离依据及主观年龄逐项展示，并标“作者声明，仍以独立审查和原件资格为准”。旧prose原样展示。未知codec展示原文/未知，不当作pass。若现有candidate definitions已经能承载statement，不新增API字段。

## 首轮验收与原矩阵

先免费本地RED/GREEN；缺项新open须在reviewer调用0时失败；补齐受控声明可进入原reviewer但不自动approved。旧无policy回放hash不变，no_change/hold可沿旧路；codec已保存正文纯只读格式化且旧prose不变。之后按原授权先免费精确quote原件，再一次正向真实Run，所有门和真实业务artifact分别验收；不盲重付费。

这些是拟新增局部验收场景，目前都未执行。原剩余BTC24h、BTC72h、ETH4h、ETH24h、ETH72h五个人工组合仍各未执行，不得被局部用例或一次BTC4h成功替代。

## 时钟与后续选项

作者600秒不是系统默认；未知权威最大年龄仍未知。D探针provider比receipt晚4.664865秒只是原值差，独立零容差fail不等于Gateway/生产拒绝，不归因谁钟错。本轮只查时点格式/存在，所有来源时钟、新鲜度、cutoff仍由现有门及独审处理。

完整原件价格比较、数值/舍入核验、独立多类型decoder和固定API错误投影均移到DESIGN.md可选后续，不能再变成本轮必做项。没有需要用户重新提供的独占参数；Root实现选择仅新Task激活范围、具体内层命名和现有回执/formatter最小落点。


Root实施定稿：只对新创建、当前支持的OKX BTC/ETH USDT SWAP且publication target为trade_1m_close的admission启用；手工与调度共用既有入口，不创建或启用周期计划。策略键prepare_protection_policy，body内schema_version/scope/declaration_codec/instrument_id/instrument_ref/task_target_ref/permitted_reference_price_types共7字段，首批许可trade。实际target_ref生成后再构造策略，避免循环引用；ref沿既有decision-policy:prepare_protection_policy.v1与canonical body hash。其他旧Task/no-policy路径不追补。实际接缝若与该约定冲突先记录并协调，不编造字段。三个子任务现均仅D候选实现中，尚未验证或采用，不称已完成。
