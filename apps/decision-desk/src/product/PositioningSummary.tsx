import type { Positioning } from '../api/perpetualForecastBasis'
import './ResearchSignalBoard.css'

export const signalTime = (value: string | null | undefined) => value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '未知'
export const signalPercent = (value: number | null | undefined) => value === null || value === undefined ? '未知' : `${(value * 100).toLocaleString('zh-CN', { maximumFractionDigits: 2 })}%`
type ProbabilityRows = { outcome_id: string; value: string }[] | null | undefined
export function ProbabilityComparison({ baseline, final, positioning }: { baseline?: ProbabilityRows; final?: ProbabilityRows; positioning?: Positioning | null }) {
  return <div className="signal-probability-scroll"><table className="signal-probabilities" aria-label="基准率条件模型最终概率对照"><thead><tr><th scope="col">方向</th><th scope="col">基准率</th><th scope="col">条件模型</th><th scope="col">最终研究</th></tr></thead>
    <tbody>{(['up', 'neutral', 'down'] as const).map((id, index) => <tr key={id}><th scope="row">{['上涨', '横盘', '下跌'][index]}</th>
      <td>{signalPercent(baseline?.find(row => row.outcome_id === id) ? Number(baseline.find(row => row.outcome_id === id)!.value) : null)}</td>
      <td className={positioning?.status !== 'qualified' ? 'signal-reference' : ''}>{signalPercent(positioning?.probabilities?.[id])}</td>
      <td>{signalPercent(final?.find(row => row.outcome_id === id) ? Number(final.find(row => row.outcome_id === id)!.value) : null)}</td></tr>)}</tbody></table>
    <PositioningQualification value={positioning} />
  </div>
}
export function PositioningQualification({ value }: { value?: Positioning | null }) {
  const difference = value?.probabilities && value.reference_probabilities ? Math.max(...(['up', 'neutral', 'down'] as const)
    .map(id => Math.abs(value.probabilities![id] - value.reference_probabilities![id]))) * 100 : null
  return <div className={value?.status === 'qualified' ? 'signal-qualified' : 'signal-reference'}>
    <p>{!value ? '条件模型未接入本次研究。' : value.status === 'qualified' ? '条件模型已通过验证；研究概率仍须核对原报告。'
      : value.status === 'not_qualified' ? '条件模型未通过验证；概率已回退基准率，不代表条件优势。' : '条件模型不可用；无法形成条件优势。'}</p>
    {value?.reason && value.reason !== 'ok' && <p>{/[\u3400-\u9fff]/.test(value.reason) ? value.reason : '资格或输入条件不足，具体原因见原件。'}</p>}
    {value?.status !== 'qualified' && value?.reference_probabilities && <p>未验证模型参考估计：涨 {signalPercent(value.reference_probabilities.up)}／横 {signalPercent(value.reference_probabilities.neutral)}／跌 {signalPercent(value.reference_probabilities.down)}（仅供参考）。</p>}
    {value?.status === 'not_qualified' && difference !== null && <p>参考估计相对回退基准率的最大绝对差：{difference.toFixed(2)} 个百分点；差距不证明有效优势。</p>}
  </div>
}
type SummaryValue = Pick<Positioning, 'crowding' | 'tail' | 'state'> & { status?: string }
const stateName: Record<string, string> = { A: '多头拥挤', B: '空头拥挤', C: '去杠杆研究代理（未含清算确认）', D: '波动压缩', none: '已观测条件正常', normal: '已观测条件正常', unknown: '状态未知' }
export function PositioningSummary({ value, frozenAt }: { value?: SummaryValue | null; frozenAt?: string | null }) {
  const referenceTail = value?.status === 'not_qualified' || value?.status === 'unavailable'
  return <section className="positioning-summary" aria-label="持仓拥挤度与尾部风险">
    <p className="signal-reference">历史单源研究代理：本段拥挤度与状态来自旧模型口径；完整实时风险观测单独展示。</p>
    <p>市场状态：{stateName[value?.state ?? 'unknown'] ?? '状态待核对'}{frozenAt && <> · 研究冻结时间：{signalTime(frozenAt)}</>}</p>
    <div className="signal-crowding">{(['long', 'short'] as const).map(side => {
      const percentile = value?.crowding[side]
      return <div key={side}><div>{side === 'long' ? '多头' : '空头'}拥挤度分位 <strong>{signalPercent(percentile)}</strong></div>
        {percentile === null || percentile === undefined ? <div className="signal-empty-bar">数据不足</div> : <div className={`signal-crowding-bar ${side}`} role="meter" aria-label={`${side === 'long' ? '多头' : '空头'}拥挤度分位`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percentile * 100}><span style={{ width: `${percentile * 100}%` }} /></div>}</div>
    })}</div><small>两条是独立的历史分位，不是多空账户占比，无需合计100%。</small>
    <h4>{referenceTail ? '未来4小时：冻结历史基准路径触及频率' : '未来4小时路径尾部概率'}</h4>
    {referenceTail && <p className="signal-reference">当前条件模型未合格或输入不可用；下列值来自已冻结训练历史，不等于当前状态触发概率。</p>}
    <div className="signal-tail">{(['up_3pct', 'down_3pct', 'up_5pct', 'down_5pct'] as const).map((id, index) => <div key={id}><span>{['最高涨幅≥3%', '最低跌幅≥3%', '最高涨幅≥5%', '最低跌幅≥5%'][index]}</span><strong>{signalPercent(value?.tail[id])}</strong></div>)}</div>
    <small>路径触及概率与4小时收盘方向概率分别估计；缺失不代表零风险。</small>
  </section>
}
