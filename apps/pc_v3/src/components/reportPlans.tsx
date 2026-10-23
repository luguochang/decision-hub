import { safeSourceUrl } from '../api/report'
import type { ReportPlan, Scenario, SidePlan } from '../api/reportTypes'
import { beijingTime } from './ResearchStatus'
import { reportDecimal } from './reportDecimal'

function ScenarioTable({ stop, target }: { stop: Scenario; target: Scenario }) {
  return <div className="report-table-scroll"><table className="report-table"><caption>固定参考价入场的退出情景 · 每 1 USDT 入场名义</caption><thead><tr>
    <th>情景</th><th>毛收益</th><th>交易费</th><th>资金费估计</th><th>净值</th></tr></thead><tbody>{[['目标价', target], ['止损价', stop]].map(([name, raw]) => {
      const value = raw as Scenario
      return <tr key={String(name)}><th>{String(name)}</th><td>{reportDecimal(value.gross_return, 6)}</td><td>{reportDecimal(value.taker_cost, 6)}</td><td>{reportDecimal(value.signed_funding_estimate, 6)}</td><td>{reportDecimal(value.net_return, 6)}</td></tr>
    })}</tbody></table></div>
}
function Candidate({ value, active }: { value: SidePlan; active: boolean }) {
  const trigger = value.trigger, invalidation = value.invalidation
  return <article className="panel report-candidate"><div className="report-section-heading"><h3>{value.side === 'long' ? '做多候选' : '做空候选'}</h3><span className="phase-badge">{active ? '所选理论方向' : '未激活'}</span></div>
    <dl className="candidate-prices"><div><dt>参考入场价</dt><dd>{reportDecimal(value.entry_price)}</dd></div><div><dt>理论止损价</dt><dd>{reportDecimal(value.stop_price)}</dd></div><div><dt>理论目标价</dt><dd>{reportDecimal(value.target_price)}</dd></div></dl>
    {!value.geometry_valid && <p className="report-caption">价距无效，未补充虚构波动下限，不能激活候选。</p>}
    {value.stop_scenario && value.target_scenario && <ScenarioTable stop={value.stop_scenario} target={value.target_scenario} />}
    {trigger && invalidation && <details className="report-details"><summary>价格触发与到期失效</summary>
      <p>价格条件：{reportDecimal(trigger.lower_price)} {trigger.lower_inclusive ? '≤' : '<'} 实际价格 {trigger.upper_inclusive ? '≤' : '<'} {reportDecimal(trigger.upper_price)}</p>
      <p>北京时间 {beijingTime(trigger.valid_from)} 起，严格早于 {beijingTime(trigger.expires_at)}。</p>
      <p>实际价格 {invalidation.stop_operator === 'le' ? '≤' : '≥'} {reportDecimal(invalidation.stop_price)} 时失效或保护；未入场到期撤销，入场后目标截止时退出。</p>
    </details>}
    <RawPrecision value={value} />
  </article>
}
function RawPrecision({ value }: { value: SidePlan }) {
  const rows = [['参考入场价', value.entry_price], ['理论止损价', value.stop_price], ['理论目标价', value.target_price]]
  if (value.trigger) rows.push(['触发下界', value.trigger.lower_price], ['触发上界', value.trigger.upper_price])
  if (value.invalidation) rows.push(['失效价格', value.invalidation.stop_price])
  for (const [name, scenario] of [['目标价', value.target_scenario], ['止损价', value.stop_scenario]] as const) {
    if (scenario) rows.push([`${name}情景毛值`, scenario.gross_return], [`${name}情景交易费`, scenario.taker_cost],
      [`${name}情景资金费`, scenario.signed_funding_estimate], [`${name}情景净值`, scenario.net_return])
  }
  return <details className="report-details"><summary>查看原始价格与情景精度</summary>
    <p>显示按 HALF_EVEN：价格 2 位、情景 6 位；非零小值保留原文，不表示实际 tick/lot。</p>
    <dl>{rows.flatMap(([label, raw]) => [<dt key={`${label}:label`}>{label}</dt>, <dd key={`${label}:raw`}><code>{raw}</code></dd>])}</dl>
  </details>
}
export default function ReportPlans({ plan }: { plan: ReportPlan }) {
  const policy = plan.costs.policy, funding = plan.funding, source = safeSourceUrl(policy.source_uri)
  return <section className="report-plan-section" aria-labelledby="plan-title"><h2 id="plan-title">两侧理论方案</h2>
    <p className="report-caption">双侧仅作比较，所选方向互斥；{plan.sizing_basis}。{plan.price_status}。</p>
    <div className="report-two-columns"><Candidate value={plan.long} active={plan.selected_side === 'long'} /><Candidate value={plan.short} active={plan.selected_side === 'short'} /></div>
    <div className="panel report-costs"><h3>成本与适用条件</h3><p className="cost-policy-label">{policy.label}</p><dl className="report-facts">
      <div><dt>入场 taker 费率</dt><dd>{policy.taker_entry_rate}</dd></div><div><dt>退出 taker 费率</dt><dd>{policy.taker_exit_rate}</dd></div>
      <div><dt>资金费情景费率</dt><dd>{funding.funding_rate}</dd></div><div><dt>持有窗口内结算次数</dt><dd>{funding.settlement_count}</dd></div></dl>
      <p>按退出时实际名义金额计算交易费；正资金费率做多支付、做空收取。{funding.projection_label}。</p>
      <p className="report-caption">{plan.scenario_clock}。{plan.geometry_label}。</p>
      <p className="report-model-limit">未建模：滑点、买卖价差、成交深度及实际执行条件。情景净值不等于可实现净收益。</p>
      <div className="report-unknowns"><span>期望收益：未估计</span><span>止损触达概率：未估计</span><span>止盈触达概率：未估计</span></div>
      <details className="report-details"><summary>查看成本来源与结算时钟</summary><p>政策 {policy.policy_id} · 版本 {policy.version} · 配置于北京时间 {beijingTime(policy.configured_at)}。</p>
        <p>{source ? <a href={source} target="_blank" rel="noopener noreferrer">费用政策参考来源</a> : policy.source_uri}</p>
        <p>资金费报价收取：{beijingTime(plan.costs.quote.known_at)}；原件时钟：{beijingTime(plan.costs.quote.funding_time)} → {beijingTime(plan.costs.quote.next_funding_time)}（北京时间）。</p>
        <p>实际周期 {funding.interval_microseconds} 微秒；已公布时钟 {funding.published_time_count} 次，按周期延伸时钟 {funding.projected_time_count} 次。{funding.clock_count_label}。</p>
        <p>{funding.first_settlement && funding.last_settlement ? `情景结算时点：${beijingTime(funding.first_settlement)} 至 ${beijingTime(funding.last_settlement)}（北京时间）。` : '已知报价时钟下，窗口内无资金结算。'}</p>
        <code>{plan.costs.quote.source_id}</code></details>
    </div>
  </section>
}
