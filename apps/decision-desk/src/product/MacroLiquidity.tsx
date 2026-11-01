import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { settingsApi } from '../api/decisionSettings'
import { macroLiquidityApi, type MacroLiquiditySnapshot } from './macroLiquidityApi'
import './MacroLiquidity.css'

type Metric = MacroLiquiditySnapshot['metrics'][number]
const units: Record<string, string> = { billion_usd: '十亿美元', billions_usd: '十亿美元', bp: '基点', percent: '%', index: '指数' }
const number = (value: string) => Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 4 })
const time = (value: string) => new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const signed = (value: string | null) => value === null ? '未知' : `${Number(value) > 0 ? '+' : ''}${number(value)}`
function MetricTile({ metric }: { metric: Metric }) {
  const percentile = metric.percentile_1y === null ? null : Number((Number(metric.percentile_1y) * 100).toFixed(2))
  return <article className="macro-liquidity-metric" data-metric={metric.id}>
    <h3>{metric.label}</h3><p className="macro-liquidity-value">{metric.value === null ? '未知' : number(metric.value)}
      {metric.value !== null && <small>{units[metric.unit] ?? metric.unit}</small>}</p>
    <dl><div><dt>近一年分位</dt><dd>{percentile === null ? '未知' : `${percentile}%`}</dd></div>
      <div><dt>观察日期</dt><dd>{metric.observation_date ?? '未知'}</dd></div>
      <div><dt>可见时间（北京时间）</dt><dd>{metric.available_at ? <time dateTime={metric.available_at}>{time(metric.available_at)}</time> : '未知'}</dd></div>
      {metric.id === 'net_liquidity' && <><div><dt>周变化（十亿美元）</dt><dd>{signed(metric.weekly_change)}</dd></div>
        <div><dt>四周变化（十亿美元）</dt><dd>{signed(metric.four_week_change)}</dd></div></>}
    </dl>
    {percentile !== null && <div className="macro-liquidity-percentile" aria-hidden="true"><span style={{ width: `${percentile}%` }} /></div>}
  </article>
}
export function MacroLiquidityView({ snapshot }: { snapshot: MacroLiquiditySnapshot }) {
  return <><p className="product-muted macro-liquidity-timing">按配置推定发布时间；当前修订值，非历史PIT。美元H.10实际按周发布，日度T+1仅为指定估计。</p>
    <p className="product-muted">配置的发布时间用于可见性对齐，当前修订值不能证明历史版本。查看时点（北京时间）：<time dateTime={snapshot.as_of}>{time(snapshot.as_of)}</time>。</p>
    <div className="macro-liquidity-grid">{snapshot.metrics.map(metric => <MetricTile key={metric.id} metric={metric} />)}</div>
    {Object.keys(snapshot.gaps).length > 0 && <details className="macro-liquidity-gaps"><summary>数据缺口与口径（{Object.keys(snapshot.gaps).length} 项）</summary>
      <ul>{Object.entries(snapshot.gaps).map(([id, reason]) => <li key={id}>{snapshot.metrics.find(metric => metric.id === id)?.label ?? id}：{reason}</li>)}</ul></details>}
  </>
}
function signedOwner() { try { return settingsApi.session()?.owner_id ?? null } catch { return null } }
export function MacroLiquidity() {
  const [session, setSession] = useState(() => ({ owner: signedOwner(), epoch: 0 }))
  useEffect(() => {
    const changed = () => setSession(previous => ({ owner: signedOwner(), epoch: previous.epoch + 1 }))
    for (const event of ['decision-hub-settings-session-changed', 'decision-hub-settings-session-unavailable']) window.addEventListener(event, changed)
    return () => { for (const event of ['decision-hub-settings-session-changed', 'decision-hub-settings-session-unavailable']) window.removeEventListener(event, changed) }
  }, [])
  const query = useQuery({ queryKey: ['macro-liquidity', session.owner, session.epoch],
    queryFn: ({ signal }) => macroLiquidityApi.read(undefined, signal), enabled: Boolean(session.owner),
    retry: false, staleTime: Infinity, refetchOnWindowFocus: false })
  const snapshot = session.owner && query.data?.owner_id === session.owner ? query.data : null
  return <section className="product-card macro-liquidity" aria-label="宏观流动性"><div className="product-card-head"><h2>宏观流动性</h2>
    <button className="button secondary" disabled={!session.owner || query.isFetching} onClick={() => { void query.refetch() }}>刷新流动性</button></div>
    {!session.owner ? <p className="product-muted">请使用开发实例私有入口配对，以读取宏观流动性。</p> : <>
      {query.isLoading && <p role="status">正在读取宏观流动性…</p>}
      {query.isError && <p role="alert">宏观流动性读取失败：{query.error.message}</p>}
      {snapshot && <MacroLiquidityView snapshot={snapshot} />}</>}
  </section>
}
