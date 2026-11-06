# Typed protection declaration completeness Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans task-by-task. All checkboxes below are unexecuted.

**Goal:** 新冻结策略的open候选缺项早报，paid reviewer调用0；不评价经济/时钟/数值正确性。

**Architecture:** 既有admission.policies冻结激活；一个TS声明codec复用canonical与已有引用集；prepare前置返回既有可读错误。已有报告只读formatter识别新codec，旧prose不变；不用新API、价格引擎或Python验证镜像。

**Tech Stack:** 现有Python绑定生产、TypeScript/Zod、Vitest/pytest、现有报告展示；无新依赖。

**Spec:** [DESIGN_PHASE1.md](E:/project/study/codex/dsh/decision-hub/docs/diagnosis-2026-10-23/PREPARATION_DECLARATION_DESIGN_2026-11-06.md)。本文件是本轮执行计划，优先于完整IMPLEMENTATION_PLAN.md；旧完整候选只供后续选择。

## Global Constraints

- 不自动取得/生成报价、SL/TP、距离或概率；不写回作者statement/draft。
- 不新增价格真值、时钟新鲜度、数值/舍入比较门；这些完全沿用既有来源门和独审。
- 不改approved/finalize/closingreserve/预算/执行门；不为所有研究强制ticker。
- 新policy由真实admission/Task绑定激活；模型不可opt-out；旧no-policy回放字节/hash不变。
- no_change/hold不强制codec；不新增outeradmission版本或旧顶层DTO字段。
- 不新增通用price decoder、TS/Python BigInt定价或错误API投影；原首页首因保留。

## Review Focus

1. 删除新policy后降级legacy：Task1真实绑定链拒绝。
2. 声明field齐但跨候选/假引用：Task2精确绑定拒绝。
3. 新codec结构通过被误称经济/新鲜/数学合格：Task2/3必须保持原reviewer及文案边界。
4. 旧prose和历史prepare：Task2/3原字节/hash/显示不变。
5. 非canonical重复key、数值字符串和超长边界：Task2拒绝，且不回填内容。

## 首轮Task map（约8个生产落点，优先复用，禁止扩成价格引擎）

1. perpetual_research_binding.py：新admission policies增加{body,ref}内层策略，原_read/_save/bind/read链。
2. 新extensions/dsh/decision-hub/src/perpetual-protection-declaration.ts：唯一新完整性codec/绑定模块。
3. perpetual-preparation.ts：prepare options取得经认证冻结策略及已有引用集。
4. final-review-gate.ts：入口/历史重建按所属Task策略调用；approved门不改。
5. perpetual_profile.py及必要synthesis-tool-schema.ts：只对新策略说明新codec与缺项；事件计划边界不变。
6. 已有candidate definitions的只读formatter最小落点：实施者先读当前body.statement显示链，再选Python producer或现有前端组件其中最小一处；不新增API字段。准确文件写入该Task首个审查记录，不猜新协议。

不修改canonical旧schema或生成产物，不新增Python保护验证器，不新增多price原件decoder。SERVER_ROLES已有policies，除实际透传证明需要外不改review_materials。

## Task 1：冻结新策略及兼容测试

**Files:** packages/kernel/decision_hub_kernel/application/perpetual_research_binding.py；新tests/decision_product/test_perpetual_protection_policy.py。

**Interfaces:** 新policy.body字段见Design；沿现有policies[key]={body,ref}写入。调用方已有认证binding同时验证admission_ref/original_task_hash；不造policies_ref顶层字段。无新outerversion注册。

- [ ] RED：旧policies和旧admission字节/hash不变；新entry改变body/admission_ref而不谎称原ResearchSessionRequest hash变化；删改entry、未知inner version、错instrument/target不能降级legacy。
- [ ] 运行 python -m pytest tests/decision_product/test_perpetual_protection_policy.py -q，确认具体失败。
- [ ] 在binding.py构造policies的现有681附近只对新admission加条目；复用_read169/_save187/bind_task875/read_binding954–989身份链和1029透传，不触旧row。Root定稿新手动/新调度Task的启用范围。
- [ ] GREEN上述测试，加窄test_perpetual_research_binding.py，确认旧Task阅读/绑定不变。
- [ ] 提交小commit，记录源码/fixture/结果SHA。此任务没有新报价或模型请求。

## Task 2：声明完整性codec和prepare入口（核心交付）

**Files:** 新perpetual-protection-declaration.ts；perpetual-preparation.ts；final-review-gate.ts；perpetual_profile.py/必要synthesis-tool-schema.ts；新tests/perpetual-protection-declaration.spec.ts；扩现有perpetual-preparation-lifecycle.spec.ts。

**Interfaces:** parseProtectionDeclaration(statement:string):ProtectionDeclaration；validateProtectionCompleteness(input:{draft,catalog,authenticatedPolicy,instrumentBinding}):readonly ProtectionDeclarationIssue[]。Issue={code,candidate_id,statement_path,field_path,message}。函数只解析结构/角色/候选/已有ref绑定，无网络/当前钟/数值推导或修复返回。catalog和policy只能来自已认证context，不取模型的flag。

- [ ] RED：新policy open缺codec、null价格/原时点/SL/TP/距离、缺rationale/basis、错误类型/非canonical/重复key/8k越界、错候选/合约、未知或非许可声明price_type、ref/hash无法解析或别名歧义，分别返回精确缺项。
- [ ] RED：所有内层ref必须可在已有catalog精确解析且被外层evidence_refs覆盖；不把trace-only ref或statement自身hash当事实。这里只测引用存在/绑定，不测引用内容支持价格。
- [ ] RED：本Run第三稿原字节在旧无policy下重建原hash；同稿放新policy因无codec失败且reviewer spy调用0；补齐受控新声明可进入原reviewer，negative verdict仍不能finalize；no_change/hold走原路。
- [ ] RED：受控声明即使价格/时钟/SLTP数学关系不合理，只要类型/存在/绑定正确，本codec不能声称完成这些判断；原来源门/独审仍可拒绝。使用+4.664865秒时点差验证本轮不新增统一顺序断言。断言draft深相等未变，无suggested_price。
- [ ] 运行 pnpm --dir extensions/dsh/decision-hub exec vitest run tests/perpetual-protection-declaration.spec.ts tests/perpetual-preparation-lifecycle.spec.ts --maxWorkers=1 --minWorkers=1，确认RED。
- [ ] 实现闭集canonical JSON codec与已有可用引用集合解析，转现有tool/Zod错误；只按冻结policy启用。prompt解释完整必填字段，不引入权威600秒、不代替独审、不改变事件typed计划规则。
- [ ] GREEN同spec和受影响strict检查；用项目官方局部plugin构建流程核实际产物。独立代码peer只看激活/legacy/原门未放宽和reviewer0证据，不跑旧全suite。
- [ ] 提交核心commit及RED/GREEN/peer。禁止把该绿色称为真实价格/新鲜度/经济或数学资格通过。

## Task 3：原回执可读与已保存声明只读格式化

**Files:** 现有研究工具回执显示和candidate definitions.statement显示链的最小一处；沿perpetual_candidate_definitions.py及当前报告组件查找，精确落点在本Task第一步记录后再改；对应既有组件窄test。

**Interfaces:** formatRecognizedProtectionStatement(statement):纯展示结果或原文。recognized新codec展示字段与“作者声明，仍以独立审查和原件资格为准”；旧prose保持原文。没有新API或新执行权限。

- [ ] 只读追一条已认证prepare错误与一份已保存definition到现有显示处，把实际文件/producer写入commit说明；若原工具回执已可读，只补codec作者指引，不扩投影。
- [ ] RED：缺项含候选/字段位置，原回执可追；recognized声明可读；旧prose原样；未知/畸形codec不伪造通过；后续收尾错误不改原真实首因。
- [ ] 实现最小纯只读formatter和文案；不改原首页失败保留、不截断旧错误、不把结构通过称金融合格。
- [ ] 运行受影响组件单spec和现有构建；本地1440/390只核这处可读性，不重跑全面界面矩阵。
- [ ] 提交展示commit，记录实际文件与证据。

## 真实验收与剩余工作记录

- [ ] 免费本地缺项拦截/reviewer0、legacy/hash、formatter三类证据通过后，按原授权先核既有采集归档路径的精确quote原件，再一次正向真实Run；不新设自动付费重试。
- [ ] 原来源/时钟/独审/approved finalize继续各自决定；分别记录Native终态、业务artifact、报告可读，不用Native completed替代业务成功。
- [ ] 原BTC24h、BTC72h、ETH4h、ETH24h、ETH72h五个人工组合仍各未执行，局部场景或一次BTC4h不替代。任何未执行/外部阻塞均留原台账。

本轮全部checkbox未执行；只交付D-only设计/计划。完整数值/原件比较、BigInt、统一规则和新API投影仍为可选后续，不能扩回首轮必做。


Root实施定稿：只对新创建、当前支持的OKX BTC/ETH USDT SWAP且publication target为trade_1m_close的admission启用；手工与调度共用既有入口，不创建或启用周期计划。策略键prepare_protection_policy，body内schema_version/scope/declaration_codec/instrument_id/instrument_ref/task_target_ref/permitted_reference_price_types共7字段，首批许可trade。实际target_ref生成后再构造策略，避免循环引用；ref沿既有decision-policy:prepare_protection_policy.v1与canonical body hash。其他旧Task/no-policy路径不追补。实际接缝若与该约定冲突先记录并协调，不编造字段。三个子任务现均仅D候选实现中，尚未验证或采用，不称已完成。
