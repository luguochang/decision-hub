import type { LongWindowContext } from '../api/reportTypes'
import { beijingTime } from './ResearchStatus'

export default function ReportLongWindow({ context }: { context: LongWindowContext }) {
  return <section className="panel report-details" aria-labelledby="long-window-title">
    <h2 id="long-window-title">长周期材料与未知边界</h2>
    <p>分钟行情：最近 4 小时；小时行情：最近 {context.horizon.slice(0, -1)} 小时；资金费历史：最近 {context.horizon.slice(0, -1)} 小时。全部选入原件按冻结时点保留，训练原件独立归档。</p>
    <p>UTC 周末：目标闭区间{context.crosses_utc_weekend ? '触及' : '不触及'}周末；周末影响未知。</p>
    <p>日历未接入，事件重叠未知；流动性未测量。未知事项不代表无事件或零影响。</p>
    <details><summary>冻结窗口 · 北京时间</summary><dl>
      <dt>分钟行情窗口</dt><dd>{beijingTime(context.minute_window_start)} 至 {beijingTime(context.minute_window_end)}</dd>
      <dt>小时行情窗口</dt><dd>{beijingTime(context.hourly_window_start)} 至 {beijingTime(context.hourly_window_end)}</dd>
      <dt>资金费历史窗口</dt><dd>{beijingTime(context.funding_window_start)} 至 {beijingTime(context.funding_window_end)}</dd>
    </dl></details>
  </section>
}
