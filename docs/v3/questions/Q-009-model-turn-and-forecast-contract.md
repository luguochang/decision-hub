# Q-009：可恢复模型轮次与普通市场预测契约

- 日期：2026-10-24，Asia/Shanghai。
- 任务：T-202/T-203，后续PLAN/REVIEW复用执行壳。
- 状态：DECIDED，按用户自主裁决授权执行推荐方案。
- 前提：T-201真实两资产基率/脱库复算、T-208实际浏览器已验证；根668项测试、140文件strict零错误。

## 采用方案与范围

1. 新增组合式ModelTurnExecutor及必要小模型/辅助模块，不提前重构已验收的T-103。当前阶段的模型副作用统一由此壳负责；领域输入与输出规则留在forecast/plan/review层。只改v3模块、对应测试、报告/STATUS/本问题，无新依赖或旧Hub导入。
2. complete(context,*,slot,input_manifest,prompt,session_id=None)返回RecordedModelTurn，包含真实DshTurnResult、cassette_id与input_sha256。构造器注入CassetteStore、SessionLogStore、workspace_path、preset和可选惰性manager_factory；纯Replay不需认证/模型设置或实际Host。
3. 每槽位记录run/symbol/horizon/as_of/stage/slot、规范输入清单SHA、完整实际prompt、preset/workspace、预定session/request/stream/baseline、owner attempt。cassette命名包含runhash/stage/slothash/attempt；网络副作用之前保存意图。输入清单仅包含业务已核验数据与引用SHA，不对不断增长的整个checkpoint取hash。
4. 恢复只沿当前同run同stage的公开attempt父链；跨run/stage/slot/输入/prompt/owner错配拒绝。完成模型原件先存、日志先追加，再由业务解析；已有成功outcome纯Replay，受理不明只观察，不重建session或重发prompt。每次恢复新segment关联旧段。新审核轮次的旧completed owner不在新链时，归档旧槽位并开始本轮新意图，不能重用旧成功冒充修订。
5. 提供独立ForecastInputs加载器：反查冻结prepared、逐条原件及当前EvidenceBundle，核对真实成功DSH证明与已完成EVIDENCE attempt；从训练原件重新计算基率。不能仅解析一个可被篡改的BaseRateResult JSON就信任其计数/概率。StageContext.get_attempt仍限当前stage；上游attempt核对注入ExecutionStore公开只读查询，不放宽原边界。
6. LLM prompt只包含基率摘要、当前已核验关键证据/反证与明确4h目标/未校准标记。全年小时原件、全部样本列表、不断增长的审计journal不灌入prompt。程序保留完整原件引用供快照与复算。

## T-202主观估计

输入包含基率与来源、冻结时点、当前证据、4h目标定义。模型输出up/down/neutral三概率、非空调整理由及真实证据引用；程序检查有限、各在[0,1]且和1（既有1e-6容差）、引用来自本轮证据。保存六位概率、相对基率偏移和真实模型轮次凭据。超出合法分布拒绝，不偷偷归一化坏输入，不用1/3填缺。

## T-203独立三视角

宏观/市场资金与衍生品/价格与反方核对三个角色，各用独立session与相同冻结输入；prompt不能提前看到其他视角输出。可串行，先保存每槽结果；崩溃恢复已完成槽只回放、未明槽只观察。

逐方向取三个概率中位数，再按非零总质量归一化，确定性分配六位残差保持和1。三组one-hot会使中位数全零，此时明确PROBABILITY_SUM_INVALID(zero_median_mass)，不静默换均值或假1/3。分歧度固定为最大两视角总变差距离max(sum(abs(p_i-p_j))/2)，保留公式、原视角、基率、None市场锚点/校准器和“研究估计，未校准”。

## 验证与边界

先TDD再实现、作者交叉复核和根集成。必测身份/槽位/输入/父链、session创建或prompt受理不明、业务坏答离线恢复、多槽崩溃和新轮归档；概率/引用/独立上下文/中位数零质量与六位残差。实际模型验证由根统一单次执行；真实失败先录制并本地RED/GREEN，再一次修复验证，绝不增加超时/重试或缩减证据。

此阶段不做自动校准、市场锚点、真实下单或缩短最终自然时间指标。没有真实发布与PC报告前不宣称完整合格研究。
