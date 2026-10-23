import { reportExportUrl } from '../api/report'
import type { Probabilities, ReportData } from '../api/reportTypes'
import { beijingTime } from './ResearchStatus'
import { reportDecimal } from './reportDecimal'
import ReportLongWindow from './reportLongWindow'
import ReportActivation from './reportActivation'

const directions = [['up', '上涨'], ['down', '下跌'], ['neutral', '横盘']] as const
export function ProbabilityRow({ values }: { values: Probabilities }) {
  return <div className="report-probabilities">{directions.map(([key, label]) => <div key={key}>
    <span>{label}</span><strong>{(values[key] * 100).toFixed(2)}<small>%</small></strong>
    <div className={`probability-track ${key}`}><span style={{ width: `${values[key] * 100}%` }} /></div>
    <details><summary>原始概率</summary><code>{String(values[key])}</code></details>
  </div>)}</div>
}
export default function ReportOverview({ report }: { report: ReportData }) {
  const plan = report.plan, watch = plan.selected_side === 'watch'
  return <>
    <div className="report-toolbar"><a href="/">← 返回研究工作台</a><div>
      <a className="export-link" href={reportExportUrl(report.report_id, 'json')} download>下载 JSON</a>
      <a className="export-link" href={reportExportUrl(report.report_id, 'html')} download>下载 HTML</a>
    </div></div>
    <div className="page-heading"><div><p className="eyebrow">RESEARCH REPORT</p>
      <h1>{report.symbol.startsWith('BTC') ? 'BTC' : 'ETH'} · {report.horizon.slice(0, -1)} 小时研究报告</h1>
      <p className="subtitle">{beijingTime(report.as_of)} 北京时间 · 数据冻结后独立审核</p>
    </div><span className="phase-badge">PAPER · 未校准</span></div>
    <section className="panel report-hero" aria-labelledby="decision-title">
      <div className="report-decision"><div><p className="report-kicker">本次结论</p><h2 id="decision-title">{watch ? '观望' : plan.activation ? `${plan.selected_side === 'long' ? '做多' : '做空'}研究候选 · 未激活` : plan.selected_side === 'long' ? '做多理论候选' : '做空理论候选'}</h2></div>
        <p>{watch ? '两侧候选均不激活，满足解除条件后仍需重新研究与审核。' : '仅所选方向为理论候选，PAPER执行条件另行核验。'}</p></div>
      <ProbabilityRow values={plan.forecast.probabilities} />
      <dl className="report-facts"><div><dt>冻结参考价 · USDT</dt><dd className="decimal-value">{reportDecimal(plan.reference_price)}</dd></div>
        <div><dt>目标截止 · 北京时间</dt><dd>{beijingTime(report.target_end)}</dd></div>
        <div><dt>参考行情时点 · 北京时间</dt><dd>{beijingTime(plan.reference_at)}</dd></div>
        <div><dt>三视角分歧度 · 最大总变差</dt><dd>{String(plan.forecast.disagreement)}</dd></div></dl>
      <p className="report-caption">{plan.forecast.calibration_label} · 历史匹配样本 {plan.forecast.base_rate.matched_count} 条；方向概率不代表止盈止损触达概率。</p>
      <details className="report-details"><summary>原始参考价</summary><code>{plan.reference_price}</code></details>
    </section>
    {plan.forecast.long_window && <ReportLongWindow context={plan.forecast.long_window} />}
    {plan.activation && <ReportActivation activation={plan.activation} />}
    {watch && <section className="report-watch" aria-labelledby="watch-title"><h2 id="watch-title">观望解除条件</h2>
      <ul>{plan.release_conditions.map((condition, index) => <li key={index}>{condition}</li>)}</ul></section>}
    <section className="report-reasons" aria-labelledby="reasons-title"><h2 id="reasons-title">三视角判断依据</h2>
      <div className="report-three-columns">{plan.forecast.views.map(view => <article className="panel report-reason" key={view.view_key}><h3>{view.role}</h3><p>{view.adjustment_reason}</p>
        <p className="report-caption">{directions.map(([key, label]) => `${label} ${(view.probabilities[key] * 100).toFixed(2)}%`).join(' · ')}</p></article>)}</div>
      <details className="report-details"><summary>查看经验基率与报告身份</summary><p>经验基率：{directions.map(([key, label]) => `${label} ${(plan.forecast.base_rate.probabilities[key] * 100).toFixed(2)}%`).join(' · ')}，未校准。</p>
        <dl><dt>报告 ID</dt><dd><code>{report.report_id}</code></dd><dt>研究 ID</dt><dd><code>{report.run_id}</code></dd><dt>报告生成 · 北京时间</dt><dd>{beijingTime(report.created_at)}</dd></dl></details>
    </section>
  </>
}
