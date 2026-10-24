import type { PlanActivation, ActivationRequirement } from '../api/reportActivationTypes'

function Requirements({ items }: { items: ActivationRequirement[] }) {
  return <ul>{items.map(item => <li key={item.id}><span className="phase-badge">未核验</span> {item.description}</li>)}</ul>
}
export default function ReportActivation({ activation }: { activation: PlanActivation }) {
  return <section className="panel report-watch" aria-labelledby="activation-title">
    <h2 id="activation-title">两侧激活前置条件</h2>
    <p>两侧当前均未激活。价格进入区间、研究方向选择及审核通过均不签发下单许可。</p>
    <p className="report-caption">{activation.selection_audit.interpretation}</p>
    <div className="report-two-columns">{activation.sides.map(side => <article key={side.side}>
      <h3>{side.side === 'long' ? '做多' : '做空'} · {side.candidate_status === 'selected' ? '研究候选' : side.candidate_status === 'watch' ? '观望' : '未选方向'} · 未激活</h3>
      <details className="report-details"><summary>继续观望</summary><Requirements items={side.continue_watch} /></details>
      <details className="report-details"><summary>解除与执行前置条件</summary><Requirements items={side.release_requirements} /></details>
    </article>)}</div>
    <h3>未知因素与处置</h3><ul>{activation.unknown_factors.map(item => <li key={item.factor}>
      <strong>{item.effect === 'execution_blocker' ? '执行阻断' : '研究限制'}</strong> · {item.requirement}
    </li>)}</ul>
    <h3>实际入场重核</h3><Requirements items={activation.recheck_requirements} />
  </section>
}
