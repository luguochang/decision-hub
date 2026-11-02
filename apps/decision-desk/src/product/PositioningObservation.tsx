import type { PositioningFullObservation } from '../api/perpetualForecastBasis'
import { signalPercent, signalTime } from './PositioningSummary'

const names: Record<string, string> = { A: '多头拥挤', B: '空头拥挤', C: '去杠杆条件已满足', D: '波动压缩', none: '已观测条件未触发', unknown: '状态未知' }
function gapReason(reason: string) {
  if (reason.startsWith('funding_okx:reference_90d')) return 'OKX 90天资金费参考不足'
  if (reason.startsWith('funding_binance:reference_90d')) return 'Binance 90天资金费参考不足'
  if (reason === 'liquidation_confirmation') return '清算确认未知'
  if (reason.includes('current_missing_or_stale')) return '当前交易所资金费缺失或过期'
  if (reason.includes('period_incompatible') || reason.includes('cadence')) return '双源资金费周期尚未核验一致'
  return '必要特征或完整来源尚未就绪'
}
export function PositioningObservation({ value, frozen = false }: { value?: PositioningFullObservation | null; frozen?: boolean }) {
  const title = frozen ? '研究冻结的双源风险观测' : '双源实时风险观测'
  return <section data-full-positioning aria-label={title}><h4>{title}</h4>
    {!value ? <p>完整实时观测尚未形成，当前风险未知。</p> : <>
      <p>{frozen ? '冻结状态' : '实时状态'}：{names[value.state]} · 观测时间 {signalTime(value.as_of)}。</p>
      <p>资金费标准分：{value.values.f3 === null ? '未知' : value.values.f3}；历史分位：{signalPercent(value.funding.f3_percentile)}。</p>
      <div className="signal-crowding">{(['long', 'short'] as const).map(side => <div key={side}>
        <span>{side === 'long' ? '多头' : '空头'}拥挤度分位：{signalPercent(value.crowding[side])}</span>
        {value.crowding[side] === null ? <div className="signal-empty-bar">数据不足</div> : <div className={`signal-crowding-bar ${side}`} role="meter"
          aria-label={`实时${side === 'long' ? '多头' : '空头'}拥挤度分位`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={value.crowding[side]! * 100}>
          <span style={{ width: `${value.crowding[side]! * 100}%` }} /></div>}
      </div>)}</div>
      <p>Binance／OKX 90天参考数：{value.funding.per_venue.binance.reference_count}／{value.funding.per_venue.okx.reference_count}；
        {value.liquidation_confirmation.truth === 'true' ? '同期清算已确认' : '清算确认未知'}。</p>
      {value.missing.length > 0 && <ul>{[...new Set(value.missing.map(gapReason))].map(reason => <li key={reason}>{reason}</li>)}</ul>}
    </>}
    <p className="signal-reference">这是风险条件观测，独立于旧条件模型；不代表方向优势或操作授权。</p>
  </section>
}
