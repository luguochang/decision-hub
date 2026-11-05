import { useEffect, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { settingsApi, readSettingsSelection } from '../api/decisionSettings'
import { perpetualAdviceApi, perpetualAdviceSelection } from '../api/perpetualAdvice'
import { positioningOverviewApi, type PositioningOverview } from '../api/positioningOverview'
import { AnalysisRecordsView, useAnalysisRecords, useSharedAnalysisRecords, type AnalysisRecordsState, type AnalysisRowValue } from './AnalysisRecords'
import { MacroLiquidity } from './MacroLiquidity'
import { EventPrevisionPanel } from './EventPrevisionPanel'
import { PositioningSummary, ProbabilityComparison, signalPercent, signalTime } from './PositioningSummary'
import { PositioningObservation } from './PositioningObservation'
import { FixedStatusSummary, type SummaryOperations } from './FixedStatusSummary'
import './ResearchSignalBoard.css'

const sections = [['signal-latest', '最新判断与建议'], ['signal-market', '市场风险与宏观'], ['signal-events', '重要事件'], ['signal-history', '分析历史与效果']] as const
const statuses: Record<string, string> = { failed: '研究失败', degraded: '降级研究', rejected: '未通过审核', cancelled: '研究已取消',
  completed: '研究完成', research_only: '仅供研究', admitted: '已接收', queued: '排队中', running: '研究中', researching: '研究中', retry_wait: '等待重试' }
const actions: Record<string, string> = { open: '开仓', add: '加仓', reduce: '减仓', close: '平仓', no_change: '维持', conditional: '条件动作' }
const sides: Record<string, string> = { long: '多仓', short: '空头仓位', flat: '空仓' }
const metricNames: Record<string, string> = { oi_value: '未平仓名义金额', funding_rate: '资金费率', global_ls_ratio: '全体账户多空比',
  top_ls_ratio: '大户持仓多空比', taker_ratio: '主动买卖量比', basis: '期现基差', dvol: 'DVOL波动率', liq_long_1h: '1小时多头爆仓', liq_short_1h: '1小时空头爆仓' }
const knownMetrics = ['oi_value', 'funding_rate', 'global_ls_ratio', 'top_ls_ratio', 'taker_ratio', 'basis', 'dvol']
type Metric = PositioningOverview['instruments'][number]['metrics'][number]
const sourceErrorLabels: Record<NonNullable<Metric['error_code']>, string> = {
  provider_timeout: '来源请求超时', provider_rate_limited: '来源请求频率受限',
  provider_upstream_unavailable: '来源上游暂不可用', provider_request_rejected: '来源拒绝本次请求',
  provider_transport_unavailable: '来源连接不可用', provider_output_invalid: '来源返回内容不符合要求',
}
function modelReason(reason: string) {
  if (/[\u3400-\u9fff]/.test(reason)) return reason
  if (/bootstrap|confidence/.test(reason)) return '按月块抽样的优势区间未达到验证门槛。'
  if (/holdout/.test(reason)) return '最终留出集尚未证明不劣于基准率。'
  if (/reliability|calibration/.test(reason)) return '可靠性分档偏差未达到验证门槛。'
  if (/month/.test(reason)) return '优于基准率的月份比例尚未达到验证门槛。'
  if (/log_loss|loss/.test(reason)) return '预测损失尚未证明优于历史基准率。'
  if (/sample|insufficient/.test(reason)) return '可用历史样本不足。'
  if (/missing|unavailable/.test(reason)) return '必要的模型或输入材料尚不可用。'
  return '存在未通过的验证条件，具体原码保留在下方记录。'
}
function ModelReference({ value, model }: { value: PositioningOverview['instruments'][number] | undefined; model: PositioningOverview['model'] | undefined }) {
  return <section data-model-comparison aria-label="监测模型概率与验证门禁"><h4>条件参考估计与当前有效概率</h4>
    <p className="signal-reference">历史单源研究代理：模型概率沿用旧Binance特征，完整双源观测不输入这个模型。</p>
    <p>模型版本：{model?.model_version ?? '未知'}。{model?.status === 'not_qualified' ? '当前有效概率已回退基准率；条件参考估计不参与方向授权。' : model?.status === 'qualified' ? '当前有效概率来自已验证条件模型。' : '条件模型不可用；如有回退值，仅代表历史基准率。'}这是当前监测计算，不是新发布的研究建议。</p>
    <table className="signal-probabilities"><thead><tr><th scope="col">方向</th><th scope="col">{model?.status === 'not_qualified' ? '回退基准率' : '当前有效概率'}</th><th scope="col">条件参考估计</th><th scope="col">参考减有效（百分点）</th></tr></thead><tbody>{(['up', 'neutral', 'down'] as const).map((id, index) => {
      const actual = value?.probabilities?.[id], reference = value?.reference_probabilities?.[id]
      const delta = actual === undefined || reference === undefined ? null : (reference - actual) * 100
      return <tr key={id}><th scope="row">{['上涨', '横盘', '下跌'][index]}</th><td>{signalPercent(actual)}</td><td className="signal-reference">{signalPercent(reference)}</td><td>{delta === null ? '未知' : `${delta > 0 ? '+' : ''}${delta.toFixed(2)}`}</td></tr>
    })}</tbody></table><p className="signal-reference">参考差异不证明模型有预测优势，也不是操作胜率。</p>
    {model?.reasons.length ? <ul>{model.reasons.map((reason, index) => <li key={`${index}:${reason}`}>{modelReason(reason)}</li>)}</ul> : <p>{model?.status === 'qualified' ? '验证门禁已通过，仍须核对适用范围。' : '暂无可读取的门禁明细。'}</p>}
  </section>
}
function CurrentAdvice({ owner, epoch, symbol }: { owner: string | null; epoch: number; symbol: string }) {
  const saved = owner ? readSettingsSelection(owner) : null
  const matches = Boolean(saved?.instrument_id.includes(symbol))
  const current = useQuery({ queryKey: ['signal-current-settings', owner, epoch, saved], queryFn: () => settingsApi.current(saved!),
    enabled: Boolean(owner && saved && matches), retry: false, refetchOnWindowFocus: false, refetchInterval: 60_000 })
  const selection = matches && owner ? perpetualAdviceSelection(current.data ?? null, '4h') : null
  const advice = useQuery({ queryKey: ['perpetual-advice', owner, selection], queryFn: ({ signal }) => perpetualAdviceApi.current(selection!, signal),
    enabled: Boolean(selection), retry: false, refetchOnWindowFocus: false, refetchInterval: 60_000 })
  const value = owner && selection?.owner_id === owner ? advice.data : undefined
  return <section className="signal-current-advice" aria-label="当前已发布建议"><h3>当前已发布建议</h3>
    {!owner ? <p>请连接本机身份，再核对当前账户建议。</p> : !saved || !matches ? <p>当前标的没有已选的保存设置；当前建议未知。历史研究可在下方查看。</p>
      : current.isError || advice.isError ? <p role="alert">当前设置或建议原件读取失败，当前建议未知。</p>
        : current.isFetching || advice.isFetching ? <p role="status">正在核对当前账户、合约与设置版本…</p>
          : !value ? <p>当前保存设置尚无可核验的建议。</p>
            : <>
              <p>{value.status === 'available' ? '已发布，仍在原有效期内' : value.status === 'expired' ? '已到期，仅作历史参考'
                : value.status === 'invalidated' ? '原条件已失效' : value.status === 'failed' ? '本次研究未完成'
                  : value.status === 'settings_changed' ? '设置已变化，请到设置页回读' : value.status === 'researching' ? '研究中，尚无建议' : '尚无已发布建议'}</p>
              {value.revision && <p>{actions[value.revision.selected_candidate.action] ?? '原方案'} · {sides[value.revision.selected_candidate.target_side] ?? '方向待核对'}；有效至 {signalTime(value.revision.valid_until)}。</p>}
              {value.run_id && <a href={`#/report?run=${encodeURIComponent(value.run_id)}`}>查看这份建议的原报告</a>}
            </>}
    <a href="#/settings">查看已保存设置与原操作入口</a>
  </section>
}
function LatestResearch({ rows, owner, epoch, loading }: { rows: AnalysisRowValue[]; owner: string | null; epoch: number; loading: boolean }) {
  const [symbol, setSymbol] = useState<'BTC' | 'ETH'>('BTC')
  const matching = [...rows].filter(row => row.detail?.instrument_id?.includes(symbol) && row.detail?.horizon === '4h')
    .sort((a, b) => b.run.created_at.localeCompare(a.run.created_at) || b.run.run_id.localeCompare(a.run.run_id))
  const latest = matching[0], detail = latest?.detail
  const uncertain = rows.some(row => !row.detail && (!latest || row.run.created_at >= latest.run.created_at))
  const previous = matching.slice(1).find(row => row.detail?.final_probabilities && row.run.artifact_id)
  return <><div className="signal-symbols" role="group" aria-label="研究标的">{(['BTC', 'ETH'] as const).map(asset => <button className="button secondary" key={asset} type="button" aria-pressed={symbol === asset} onClick={() => setSymbol(asset)}>{asset}</button>)}<span>4小时方向研究</span></div>
    <CurrentAdvice owner={owner} epoch={epoch} symbol={symbol} />
    <div data-latest-run={uncertain ? undefined : latest?.run.run_id}><h3>{uncertain && owner ? '已核验历史研究（最新尚未确认）' : '最近一次研究（历史记录）'}</h3>
      {!owner ? <p>尚无研究可供当前身份核对；请先配对本机身份。</p> : loading ? <p role="status">正在读取研究记录…</p>
        : !latest ? <p>尚无研究可供这个标的与4小时期限展示。</p>
          : <><p><strong>{statuses[detail?.run_status ?? latest.run.status] ?? '状态待核对'}</strong> · 发起时间 {signalTime(latest.run.created_at)}。</p>
            {rows.some(row => !row.detail) && <p className="signal-reference">部分研究原件尚未核验，最新记录覆盖仍需核对。</p>}
            {(latest.run.status === 'failed' || detail?.error_code) && <p>最近研究未形成可用建议；失败原码及已取得材料保留在分析历史。</p>}
            <p>{detail?.action ? `历史建议：${actions[detail.action.action] ?? '原方案'} · ${sides[detail.action.target_side] ?? '方向待核对'}` : '尚未形成已发表建议。'}</p>
            {detail?.reason && <p>{detail.reason}</p>}<p>历史建议有效至：{signalTime(detail?.valid_until)}；不能代替当前操作授权。</p>
            <a href={`#/${latest.run.artifact_id ? 'report' : 'runs'}?run=${encodeURIComponent(latest.run.run_id)}`}>核对这次研究原件与原因</a></>}
      <ProbabilityComparison baseline={detail?.baseline_probabilities} final={detail?.final_probabilities} positioning={detail?.positioning} />
      {detail?.positioning && <p>本次研究冻结数据：{signalTime(detail.positioning.as_of)} · 模型 {detail.positioning.model_version ?? '未知'}。</p>}
      {previous && <details><summary>上一份历史研究（不替代最近一次）</summary><p>{signalTime(previous.run.created_at)} · {statuses[previous.run.status]}</p><a href={`#/report?run=${encodeURIComponent(previous.run.run_id)}`}>查看上一份原报告</a></details>}
    </div></>
}
function MetricFailure({ row }: { row: Metric }) {
  if (row.status !== 'error') return null
  return <><p>{row.error_code ? `失败原因：${sourceErrorLabels[row.error_code]}` : '失败原因未知（本条记录未提供分类）。'}</p>
    <details><summary>失败记录与原始响应引用</summary><p>失败分类原码：<code>{row.error_code ?? '未知'}</code>。</p>
      {row.raw_sha256 ? <><p>原始响应 SHA256：<code>{row.raw_sha256}</code></p><p>服务端保存的原始响应引用；页面未重新核验其内容。</p></>
        : <p>原始响应引用未知；本条记录没有可引用的原始响应。</p>}
    </details></>
}
function MarketMetrics({ value }: { value: PositioningOverview['instruments'][number] | undefined }) {
  const rows = knownMetrics.flatMap(metric => value?.metrics.filter(row => row.metric === metric) ?? [])
  const missing = knownMetrics.filter(metric => !rows.some(row => row.metric === metric))
  return <><div className="signal-market-metrics">{rows.map(row => <article key={`${row.venue}:${row.metric}`}><h4>{metricNames[row.metric]} · {row.venue}</h4>
    <strong>{row.value === null ? '未知' : Number(row.value).toLocaleString('zh-CN', { maximumFractionDigits: 6 })}</strong>
    <small>{row.status === 'error' ? '本次读取失败' : row.status === 'partial' ? '覆盖不完整' : '已保存观测'} · 数据时段 {signalTime(row.period_end)}</small>
    <small>收到时间 {signalTime(row.fetched_at)} · <a href={row.source_url} target="_blank" rel="noreferrer">来源</a></small><MetricFailure row={row} /></article>)}</div>
    {missing.length > 0 && <p>未知指标：{missing.map(metric => metricNames[metric]).join('、')}。</p>}
    {value?.metrics.filter(row => row.metric.startsWith('liq_')).map(row => <details key={`${row.venue}:${row.metric}`}><summary>{metricNames[row.metric]} · {row.value ?? '未知'}{row.status === 'partial' ? '（窗口覆盖不完整）' : ''}</summary><p>仅实时风险参考，不进入方向模型；未覆盖时不能当零。</p><p>观测 {signalTime(row.period_end)}；收到 {signalTime(row.fetched_at)}</p><MetricFailure row={row} /><pre>{JSON.stringify(row.coverage ?? null, null, 2)}</pre></details>)}</>
}
function displayAlertMessage(message: string) {
  if (!/[\u3400-\u9fff]/.test(message)) return '已记录风险条件变化，详情见评估原件。'
  return message.replace(/((?:^|[。；，])(?:多头(?:拥挤)?分位|空头(?:拥挤)?分位|资金费z|账户比分位|OI变化分位)=)None(?=[。；，]|$)/g, '$1未知')
}
function MonitoringAlerts({ alerts }: { alerts: PositioningOverview['instruments'][number]['alerts'] | undefined }) {
  return <section aria-label="监测告警与历史"><h4>监测告警与历史</h4>
    {!alerts?.length ? <p className="product-muted">暂无可显示的已保存告警记录；不代表当前无风险。</p> : <>
      <p className="product-muted">告警状态以上方监测时点为准；已解除记录仍保留为历史。</p>
      {alerts.map(alert => <article className={`signal-alert${alert.state === 'resolved' ? ' signal-alert-resolved' : ''}`} data-alert-state={alert.state} key={`${alert.rule_id}:${alert.observed_at}`}>
        <strong>{alert.state === 'active' ? '当前告警（未解除）' : alert.state === 'resolved' ? '已解除（历史告警）' : '告警状态未知'}</strong>
        <p>{displayAlertMessage(alert.message)}</p>
        {'alarm_kind' in alert && alert.alarm_kind === 'positioning_observation' && <p className="signal-reference">基础风险观测已记录；当前状态尚无合格的操作保护建议。</p>}
        <small>原告警观测时间（北京时间）：<time dateTime={alert.observed_at}>{signalTime(alert.observed_at)}</time>。</small>
        {alert.state === 'resolved' && <p className="product-muted">此处保留当时的提醒，不表示这项告警当前仍在触发。</p>}
      </article>)}
    </>}
  </section>
}
type SignalBoardProps = { focus?: string | null; events?: ReactNode; operations?: SummaryOperations }
export function ResearchSignalBoard(props: SignalBoardProps) {
  const records = useSharedAnalysisRecords()
  return records ? <ResearchSignalBoardView {...props} records={records} /> : <StandaloneSignalBoard {...props} />
}
function StandaloneSignalBoard(props: SignalBoardProps) {
  const records = useAnalysisRecords()
  return <ResearchSignalBoardView {...props} records={records} />
}
function ResearchSignalBoardView({ focus, events, records, operations }: SignalBoardProps & { records: AnalysisRecordsState }) {
  const [symbol, setSymbol] = useState<'BTCUSDT' | 'ETHUSDT'>('BTCUSDT')
  const overview = useQuery({ queryKey: ['positioning-overview', records.owner, records.epoch], queryFn: ({ signal }) => positioningOverviewApi.read(signal),
    enabled: Boolean(records.owner), retry: false, refetchInterval: 60_000, refetchOnWindowFocus: false })
  const snapshot = records.owner && overview.data?.owner_id === records.owner ? overview.data : null
  const instrument = snapshot?.instruments.find(row => row.symbol === symbol)
  const observation = snapshot?.schema_version === 'positioning-overview.v2'
    ? snapshot.instruments.find(row => row.symbol === symbol)?.live_observation : null
  const scroll = (id: string) => document.getElementById(id)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  useEffect(() => { if (focus && sections.some(([id]) => id === focus)) document.getElementById(focus)?.scrollIntoView?.({ block: 'start' }) }, [focus])
  return <div className="research-signal-board"><nav className="signal-navigation" aria-label="研究固定区域">{sections.map(([id, title]) => <button key={id} type="button" onClick={() => scroll(id)}>{title}</button>)}</nav>
    <FixedStatusSummary key={`${records.owner}:${records.epoch}`} records={records} snapshot={snapshot} snapshotFailed={overview.isError} operations={operations} />
    <section id="signal-latest" className="product-card signal-section" aria-label="最新判断与建议"><div className="product-card-head"><h2>最新判断与建议</h2><a href="#/home?focus=signal-latest">固定链接</a></div>
      {records.runs.isError && <p role="alert">研究列表读取失败，当前最新判断未知。</p>}
      <LatestResearch rows={records.rows} owner={records.owner} epoch={records.epoch} loading={records.runs.isLoading} />
    </section>
    <section id="signal-market" className="signal-section" aria-label="市场风险与宏观"><h2>市场风险与宏观</h2><div className="signal-market-layout"><section className="product-card signal-market-card"><div className="product-card-head"><h3>持仓监测与风险</h3><button type="button" className="button secondary" disabled={!records.owner || overview.isFetching} onClick={() => void overview.refetch()}>刷新监测</button></div>
      <label>监测标的 <select value={symbol} onChange={event => setSymbol(event.target.value as typeof symbol)}><option value="BTCUSDT">BTC</option><option value="ETHUSDT">ETH</option></select></label>
      {!records.owner && <p>请连接本机身份以读取最近已保存评估；当前风险未知。</p>}
      {overview.isFetching && <p role="status">正在读取已保存监测记录…</p>}
      {overview.isError && <p role="alert">持仓监测读取失败，当前风险未确认。{snapshot && '下方保留上次已读取版本。'}</p>}
      <p>当前监测数据时点：{signalTime(instrument?.as_of)} · 页面读取时点：{signalTime(snapshot?.as_of)}。</p>
      {(instrument?.status === 'stale' || instrument?.gaps.includes('positioning_snapshot_stale')) && <p role="alert">数据已陈旧，当前风险未知；下方保留最近保存值。</p>}
      <p>{snapshot?.model.status === 'qualified' ? '条件模型已通过验证' : snapshot?.model.status === 'not_qualified' ? '条件模型未通过验证，方向概率回退基准率' : '模型资格未知或不可用'} · 训练截止：{signalTime(snapshot?.model.training_cutoff)}。</p>
      <PositioningObservation value={observation} />
      <ModelReference value={instrument} model={snapshot?.model} />
      <PositioningSummary value={instrument} /><MarketMetrics value={instrument} />
      <MonitoringAlerts alerts={instrument?.alerts} />
      {(instrument?.gaps.length || snapshot?.model.reasons.length) ? <><p className="signal-reference">数据或模型存在缺口，当前记录不能证明无风险。</p><details><summary>数据缺口与模型原码</summary><pre>{JSON.stringify({ status: instrument?.status, gaps: instrument?.gaps, model: snapshot?.model }, null, 2)}</pre></details></> : null}
    </section><MacroLiquidity /></div></section>
    <section id="signal-events" className="signal-section" aria-label="重要事件"><div className="product-card-head"><h2>重要事件</h2><a href="#/market">完整事件与日历</a></div>{events ?? <EventPrevisionPanel />}</section>
    <section id="signal-history" className="signal-section" aria-label="分析历史与效果"><h2>分析历史与效果</h2><AnalysisRecordsView records={records} limit={6} /></section>
  </div>
}
