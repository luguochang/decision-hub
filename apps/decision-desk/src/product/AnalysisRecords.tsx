import { useQueries, useQuery } from '@tanstack/react-query'
import { createContext, useContext, useEffect, useId, useState, type ReactNode } from 'react'
import type { ResearchRunView } from '../api/types'
import { readSettingsSelection, settingsApi } from '../api/decisionSettings'
import { analysisRecordsApi, type AnalysisRecord } from './analysisRecordsApi'
import { PositioningQualification, signalPercent } from './PositioningSummary'
import './AnalysisRecords.css'

export type AnalysisRowValue = { run: ResearchRunView; detail?: AnalysisRecord; error?: string }
type Row = AnalysisRowValue
const time = (value: string) => new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const statusNames: Record<string, string> = { admitted: '已接收', queued: '排队中', running: '研究中', researching: '研究中',
  retry_wait: '等待重试', completed: '研究完成', degraded: '降级', research_only: '仅供研究', rejected: '未通过审核', failed: '研究失败', cancelled: '已取消' }
const actions: Record<string, string> = { open: '开仓', add: '加仓', reduce: '减仓', close: '平仓', no_change: '维持', conditional: '条件动作' }
const sides: Record<string, string> = { long: '多头', short: '空头', flat: '空仓' }
const percent = (value: string) => `${Number((Number(value) * 100).toFixed(4))}%`
function Probabilities({ values, empty }: { values?: AnalysisRecord['baseline_probabilities']; empty: string }) {
  return values ? <>{(['up', 'neutral', 'down'] as const).map((id, index) => <div key={id}>{['涨', '横', '跌'][index]} {percent(values.find(row => row.outcome_id === id)!.value)}</div>)}</> : <span>{empty}</span>
}
const scoreNumber = (value: string | null | undefined) => value === null || value === undefined || !Number.isFinite(Number(value)) ? '未知' : Number(value).toFixed(4)
function Score({ value }: { value?: AnalysisRecord }) {
  if (value?.score_error) return <>评分读取失败，原因见记录限制。<details><summary>评分读取原码</summary>{value.score_error}</details></>
  const score = value?.score
  if (!score) return <>暂无到期评分</>
  if (score.status !== 'observed' || !score.result) return <>{({ not_due: '尚未到期', pending: '到期待采集', unsupported: '评分期限未支持', observed: '结果缺失' })[score.status]}</>
  const result = score.result, loss = result.log_loss
  return <><div>实际{({ up: '上涨', neutral: '横盘', down: '下跌' })[result.actual_category]} {percent(result.actual_return_fraction)}</div>
    <div>Brier {scoreNumber(result.multiclass_brier)}</div>
    {loss && <div>log loss {loss.status === 'finite' ? scoreNumber(loss.value) : loss.status === 'infinite' ? '∞（实际方向预测为零）' : '未知'}</div>}
    {result.base_rate_comparison && <div>基准 Brier {scoreNumber(result.base_rate_comparison.base_rate_brier)}；技能 {scoreNumber(result.base_rate_comparison.brier_skill)}</div>}
    <details data-score-original><summary>评分原精度与记录</summary><p>Brier {result.multiclass_brier ?? '未知'}；log loss {loss?.value ?? '未知'}</p><pre>{JSON.stringify(score, null, 2)}</pre></details></>
}
function ConditionalProbability({ value }: { value?: AnalysisRecord }) {
  const positioning = value?.positioning
  return <>{positioning?.probabilities ? (['up', 'neutral', 'down'] as const).map((id, index) => <div key={id}>{['涨', '横', '跌'][index]} {signalPercent(positioning.probabilities![id])}</div>) : '未接入／未知'}<PositioningQualification value={positioning} /></>
}
function Reasons({ reasons }: { reasons: string[] }) {
  const visible = reasons.filter(reason => /[\u3400-\u9fff]/.test(reason)), internal = reasons.filter(reason => !/[\u3400-\u9fff]/.test(reason))
  return <>{visible.map(reason => <small className="analysis-warning" key={reason}>{reason}</small>)}{internal.length > 0 && <><small className="analysis-warning">研究或来源存在限制，原因见原码。</small><details><summary>失败原因与限制原码</summary>{internal.map(reason => <p key={reason}>{reason}</p>)}</details></>}</>
}
function AnalysisRow({ run, detail: value, error }: Row) {
  const pendingReport = run.artifact_id && value?.read_scope === 'metadata_only'
  const reasons = [...new Set([run.failure?.error_code, run.failure?.cause_code, run.stop_reason?.detail,
    value?.error_code, value?.report_error, error, ...(value?.gaps ?? [])].filter(Boolean))]
  return <tr data-run-id={run.run_id}>
    <td><time dateTime={run.created_at}>{time(run.created_at)}</time><small><a href={`#/${run.artifact_id ? 'report' : 'runs'}?run=${encodeURIComponent(run.run_id)}`}>{run.run_id}</a></small></td>
    <td>{value?.instrument_id ?? '未知'}<small>{statusNames[value?.run_status ?? run.status] ?? value?.run_status}</small>
      {value?.run_status && value.run_status !== run.status && <small>阅读口径：{statusNames[run.status]}</small>}</td><td>{value?.horizon ?? '未知'}</td>
    <td data-probability="baseline"><Probabilities values={value?.baseline_probabilities} empty={value ? '未知' : error ? '读取失败' : '读取中…'} />{value?.read_scope === 'metadata_only' && <small>准入资料</small>}</td>
    <td data-probability="conditional" className={value?.positioning?.status !== 'qualified' ? 'signal-reference' : ''}><ConditionalProbability value={value} />{value?.read_scope === 'metadata_only' && <small>准入参考</small>}</td><td data-probability="final"><Probabilities values={value?.final_probabilities} empty={pendingReport ? '报告原件待核' : value ? '未形成／未知' : error ? '读取失败' : '读取中…'} /></td>
    <td className="analysis-reason"><strong>{pendingReport ? error ? '报告原件读取失败' : '报告原件仍待核验' : value?.action ? `${actions[value.action.action] ?? value.action.action}${sides[value.action.target_side] ?? value.action.target_side}` : '未形成已发表建议'}</strong>
      {value?.reason && <details><summary>建议理由与分析</summary><p>{value.reason}</p></details>}
      <Reasons reasons={reasons as string[]} /></td>
    <td>{value?.valid_until ? <><time dateTime={value.valid_until}>{time(value.valid_until)}</time><small>历史建议</small></> : '未形成／未知'}</td>
    <td>{pendingReport ? '报告原件核验后读取评分' : <Score value={value} />}</td>
  </tr>
}
export function AnalysisRecordsTable({ rows }: { rows: Row[] }) {
  return <div className="analysis-scroll"><table className="analysis-records" aria-label="每次研究分析记录"><thead><tr>
    {['时间（北京时间） / 原记录', '标的 / 状态', '期限', '基准率（涨/横/跌）', '条件模型（涨/横/跌）', '最终（涨/横/跌）', '建议操作和理由 / 失败原因', '有效期至（北京时间）', '到期实际结果和评分'].map(label => <th scope="col" key={label}>{label}</th>)}
  </tr></thead><tbody>{rows.map(row => <AnalysisRow key={row.run.run_id} {...row} />)}</tbody></table></div>
}
export function useAnalysisRecords() {
  const mountId = useId()
  const signedOwner = () => { try { return settingsApi.session()?.owner_id ?? null } catch { return null } }
  const [session, setSession] = useState(() => ({ owner: signedOwner(), epoch: 0 }))
  const [readVersion, setReadVersion] = useState(0)
  useEffect(() => {
    const changed = () => setSession(previous => ({ owner: signedOwner(), epoch: previous.epoch + 1 }))
    for (const event of ['decision-hub-settings-session-changed', 'decision-hub-settings-session-unavailable']) window.addEventListener(event, changed)
    return () => { for (const event of ['decision-hub-settings-session-changed', 'decision-hub-settings-session-unavailable']) window.removeEventListener(event, changed) }
  }, [])
  const owner = signedOwner() === session.owner ? session.owner : null
  const runs = useQuery({ queryKey: ['analysis-records'], queryFn: analysisRecordsApi.runs, retry: false, staleTime: 30_000, refetchInterval: 30_000, refetchIntervalInBackground: false })
  const ordered = [...(runs.data ?? [])].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || b.run_id.localeCompare(a.run_id))
  const metadata = useQueries({ queries: ordered.map(run => ({
    queryKey: ['analysis-record', session.owner, session.epoch, run.run_id, run.status === 'researching' ? null : run.updated_at, run.status, run.artifact_id, readVersion, 'metadata_only', mountId],
    queryFn: ({ signal }: { signal: AbortSignal }) => analysisRecordsApi.read(run.run_id, signal, { artifact: false, createdAt: run.created_at, priority: run.artifact_id ? 0 : 1 }, 'metadata_only'), enabled: Boolean(owner),
    retry: false, staleTime: Infinity, refetchOnWindowFocus: false })) })
  const byMetadata = new Map(ordered.map((run, index) => [run.run_id, metadata[index]]))
  // Resolve every artifact's real scope before admitting any complete report.
  const reportReady = Boolean(owner) && ordered.every(run => !run.artifact_id || !byMetadata.get(run.run_id)?.isPending)
  const selected = owner ? readSettingsSelection(owner) : null
  const samePartition = (value: AnalysisRecord['partition']) => Boolean(selected && value
    && selected.account_kind === value.account_kind && selected.account_id === value.account_id
    && selected.instrument_id === value.instrument_id && selected.profile_ref === value.profile_ref)
  const selectionKey = selected ? JSON.stringify(selected) : null
  const reportRuns = ordered.filter(run => run.artifact_id && (byMetadata.get(run.run_id)?.data?.read_scope === 'metadata_only' || byMetadata.get(run.run_id)?.isError))
  const details = useQueries({ queries: reportRuns.map(run => ({
    queryKey: ['analysis-record', session.owner, session.epoch, run.run_id, run.status === 'researching' ? null : run.updated_at, run.status, run.artifact_id, readVersion, 'full', selectionKey, mountId],
    queryFn: ({ signal }: { signal: AbortSignal }) => analysisRecordsApi.read(run.run_id, signal, { artifact: true, createdAt: run.created_at, priority: samePartition(byMetadata.get(run.run_id)?.data?.partition) ? 0 : 1 }),
    enabled: reportReady, retry: false, staleTime: Infinity, refetchOnWindowFocus: false })) })
  const refresh = () => { void runs.refetch(); if (owner) setReadVersion(previous => previous + 1) }
  const byRun = new Map(reportRuns.map((run, index) => [run.run_id, details[index]]))
  const rows: Row[] = (runs.data ?? []).map(run => { const complete = byRun.get(run.run_id), scope = byMetadata.get(run.run_id)
    const detail = complete?.data ?? scope?.data
    return { run, detail: owner && detail?.owner_id === owner ? detail : undefined,
      error: owner && !complete?.data ? complete?.error?.message ?? scope?.error?.message : undefined } })
  return { rows, owner, epoch: session.epoch, runs, refresh }
}
export type AnalysisRecordsState = ReturnType<typeof useAnalysisRecords>
const AnalysisRecordsContext = createContext<AnalysisRecordsState | null>(null)
export function useSharedAnalysisRecords() { return useContext(AnalysisRecordsContext) }
function SharedAnalysisRecords({ children }: { children: ReactNode }) {
  const records = useAnalysisRecords()
  return <AnalysisRecordsContext.Provider value={records}>{children}</AnalysisRecordsContext.Provider>
}
export function AnalysisRecordsScope({ active, children }: { active: boolean; children: ReactNode }) {
  return active ? <SharedAnalysisRecords>{children}</SharedAnalysisRecords> : <>{children}</>
}

export function AnalysisRecordsView({ records, limit }: { records: AnalysisRecordsState; limit?: number }) {
  const { rows, owner, runs, refresh } = records
  const sorted = [...rows].sort((a, b) => b.run.created_at.localeCompare(a.run.created_at) || b.run.run_id.localeCompare(a.run.run_id))
  const shown = limit ? sorted.slice(0, limit) : sorted
  return <section className="product-card" aria-label="分析记录"><div className="product-card-head"><h2>分析记录</h2><span>{runs.data ? `共 ${runs.data.length} 次研究` : '全部研究'}</span><button className="button secondary" onClick={refresh}>刷新分析记录</button></div>
    <p className="product-muted">每次研究均保留，包括失败、取消与降级。基准率为冻结的90日历史频率；条件模型资格单独标注，最终概率保留原研究估计。历史建议不代表当前操作授权。</p>
    {runs.isLoading && <p role="status">正在读取分析记录…</p>}
    {runs.isError && <p role="alert">分析记录读取失败：{runs.error.message}</p>}
    {!owner && <p>请使用开发实例私有入口配对，以读取每次研究的概率、建议和评分。</p>}
    {runs.data && <><AnalysisRecordsTable rows={shown} /><div className="analysis-mobile-cards">{shown.map(({ run, detail, error }) => <article className="analysis-mobile-card" key={run.run_id}>
      <h3>{detail?.instrument_id ?? '标的未知'} · {detail?.horizon ?? '期限未知'} · {statusNames[detail?.run_status ?? run.status]}</h3><p>{time(run.created_at)}</p>
      <div className="analysis-card-probabilities"><section><h4>基准率</h4><Probabilities values={detail?.baseline_probabilities} empty="未知" /></section><section><h4>条件模型</h4><ConditionalProbability value={detail} /></section><section><h4>最终研究</h4><Probabilities values={detail?.final_probabilities} empty="未形成／未知" /></section></div>
      <p>{run.artifact_id && detail?.read_scope === 'metadata_only' ? error ? '报告原件读取失败' : '报告原件仍待核验' : detail?.action ? `${actions[detail.action.action] ?? '建议动作待核对'}${sides[detail.action.target_side] ?? ''}` : '未形成已发表建议'}</p>{detail?.reason && <details><summary>建议理由</summary><p>{detail.reason}</p></details>}
      <Reasons reasons={[run.failure?.error_code, run.stop_reason?.detail, detail?.error_code, detail?.report_error, error, ...(detail?.gaps ?? [])].filter((reason): reason is string => Boolean(reason))} />
      <p>有效期至：{detail?.valid_until ? time(detail.valid_until) : '未知'} · 历史建议</p>{run.artifact_id && detail?.read_scope === 'metadata_only' ? '报告原件核验后读取评分' : <Score value={detail} />}<a href={`#/${run.artifact_id ? 'report' : 'runs'}?run=${encodeURIComponent(run.run_id)}`}>打开原研究记录</a>
    </article>)}</div></>}
    {limit && <a className="product-link" href="#/research">查看全部分析历史与效果</a>}
    {runs.data?.length === 0 && <p>暂无研究记录。</p>}
  </section>
}
function StandaloneAnalysisRecords({ limit }: { limit?: number }) { return <AnalysisRecordsView records={useAnalysisRecords()} limit={limit} /> }
export function AnalysisRecords({ limit }: { limit?: number }) {
  const records = useSharedAnalysisRecords()
  return records ? <AnalysisRecordsView records={records} limit={limit} /> : <StandaloneAnalysisRecords limit={limit} />
}
