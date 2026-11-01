import { useQueries, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ResearchRunView } from '../api/types'
import { settingsApi } from '../api/decisionSettings'
import { analysisRecordsApi, type AnalysisRecord } from './analysisRecordsApi'
import './AnalysisRecords.css'

type Row = { run: ResearchRunView; detail?: AnalysisRecord; error?: string }
const time = (value: string) => new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const statusNames: Record<string, string> = { admitted: '已接收', queued: '排队中', running: '研究中', researching: '研究中',
  retry_wait: '等待重试', completed: '研究完成', degraded: '降级', research_only: '仅供研究', rejected: '未通过审核', failed: '研究失败', cancelled: '已取消' }
const actions: Record<string, string> = { open: '开仓', add: '加仓', reduce: '减仓', close: '平仓', no_change: '维持', conditional: '条件动作' }
const sides: Record<string, string> = { long: '多头', short: '空头', flat: '空仓' }
const percent = (value: string) => `${Number((Number(value) * 100).toFixed(4))}%`
function Probabilities({ values, empty }: { values?: AnalysisRecord['baseline_probabilities']; empty: string }) {
  return values ? <>{(['up', 'neutral', 'down'] as const).map((id, index) => <div key={id}>{['涨', '横', '跌'][index]} {percent(values.find(row => row.outcome_id === id)!.value)}</div>)}</> : <span>{empty}</span>
}
function Score({ value }: { value?: AnalysisRecord }) {
  if (value?.score_error) return <>评分读取失败：{value.score_error}</>
  const score = value?.score
  if (!score) return <>暂无到期评分</>
  if (score.status !== 'observed' || !score.result) return <>{({ not_due: '尚未到期', pending: '到期待采集', unsupported: '评分期限未支持', observed: '结果缺失' })[score.status]}</>
  const result = score.result, loss = result.log_loss
  return <><div>实际{({ up: '上涨', neutral: '横盘', down: '下跌' })[result.actual_category]} {percent(result.actual_return_fraction)}</div>
    <div>Brier {result.multiclass_brier ?? '未知'}</div>
    {loss && <div>log loss {loss.status === 'finite' ? loss.value : loss.status === 'infinite' ? '∞（实际方向预测为零）' : '未知'}</div>}
    {result.base_rate_comparison && <div>基准 Brier {result.base_rate_comparison.base_rate_brier ?? '未知'}；技能 {result.base_rate_comparison.brier_skill ?? '未知'}</div>}</>
}
function AnalysisRow({ run, detail: value, error }: Row) {
  const reasons = [...new Set([run.failure?.error_code, run.failure?.cause_code, run.stop_reason?.detail,
    value?.error_code, value?.report_error, error, ...(value?.gaps ?? [])].filter(Boolean))]
  return <tr data-run-id={run.run_id}>
    <td><time dateTime={run.created_at}>{time(run.created_at)}</time><small><a href={`#/${run.artifact_id ? 'report' : 'runs'}?run=${encodeURIComponent(run.run_id)}`}>{run.run_id}</a></small></td>
    <td>{value?.instrument_id ?? '未知'}<small>{statusNames[value?.run_status ?? run.status] ?? value?.run_status}</small>
      {value?.run_status && value.run_status !== run.status && <small>阅读口径：{statusNames[run.status]}</small>}</td><td>{value?.horizon ?? '未知'}</td>
    <td data-probability="baseline"><Probabilities values={value?.baseline_probabilities} empty={value ? '未知' : error ? '读取失败' : '读取中…'} /></td>
    <td>未接入</td><td data-probability="final"><Probabilities values={value?.final_probabilities} empty={value ? '未形成／未知' : error ? '读取失败' : '读取中…'} /></td>
    <td className="analysis-reason"><strong>{value?.action ? `${actions[value.action.action] ?? value.action.action}${sides[value.action.target_side] ?? value.action.target_side}` : '未形成已发表建议'}</strong>
      {value?.reason && <details><summary>建议理由与分析</summary><p>{value.reason}</p></details>}
      {reasons.map(reason => <small className="analysis-warning" key={reason}>{reason}</small>)}</td>
    <td>{value?.valid_until ? <><time dateTime={value.valid_until}>{time(value.valid_until)}</time><small>历史建议</small></> : '未形成／未知'}</td>
    <td><Score value={value} /></td>
  </tr>
}
export function AnalysisRecordsTable({ rows }: { rows: Row[] }) {
  return <div className="analysis-scroll"><table className="analysis-records" aria-label="每次研究分析记录"><thead><tr>
    {['时间（北京时间） / 原记录', '标的 / 状态', '期限', '基准率（涨/横/跌）', '条件模型（涨/横/跌）', '最终（涨/横/跌）', '建议操作和理由 / 失败原因', '有效期至（北京时间）', '到期实际结果和评分'].map(label => <th scope="col" key={label}>{label}</th>)}
  </tr></thead><tbody>{rows.map(row => <AnalysisRow key={row.run.run_id} {...row} />)}</tbody></table></div>
}
export function AnalysisRecords() {
  const signedOwner = () => { try { return settingsApi.session()?.owner_id ?? null } catch { return null } }
  const [session, setSession] = useState(() => ({ owner: signedOwner(), epoch: 0 }))
  useEffect(() => {
    const changed = () => setSession(previous => ({ owner: signedOwner(), epoch: previous.epoch + 1 }))
    for (const event of ['decision-hub-settings-session-changed', 'decision-hub-settings-session-unavailable']) window.addEventListener(event, changed)
    return () => { for (const event of ['decision-hub-settings-session-changed', 'decision-hub-settings-session-unavailable']) window.removeEventListener(event, changed) }
  }, [])
  const runs = useQuery({ queryKey: ['analysis-records'], queryFn: analysisRecordsApi.runs, retry: false })
  const details = useQueries({ queries: (runs.data ?? []).map(run => ({
    queryKey: ['analysis-record', session.owner, session.epoch, run.run_id, run.updated_at, run.status, run.artifact_id],
    queryFn: ({ signal }: { signal: AbortSignal }) => analysisRecordsApi.read(run.run_id, signal), enabled: Boolean(session.owner),
    retry: false, staleTime: Infinity, refetchOnWindowFocus: false })) })
  const refresh = () => { void runs.refetch(); for (const query of details) if (session.owner) void query.refetch() }
  return <section className="product-card" aria-label="分析记录"><div className="product-card-head"><h2>分析记录</h2><span>{runs.data ? `共 ${runs.data.length} 次研究` : '全部研究'}</span><button className="button secondary" onClick={refresh}>刷新分析记录</button></div>
    <p className="product-muted">每次研究均保留，包括失败、取消与降级。基准率为冻结的90日历史频率；条件模型未接入，最终概率保留原研究估计。历史建议不代表当前操作授权。</p>
    {runs.isLoading && <p role="status">正在读取分析记录…</p>}
    {runs.isError && <p role="alert">分析记录读取失败：{runs.error.message}</p>}
    {!session.owner && <p>请使用开发实例私有入口配对，以读取每次研究的概率、建议和评分。</p>}
    {runs.data && <AnalysisRecordsTable rows={runs.data.map((run, index) => ({ run,
      detail: details[index]?.data?.owner_id === session.owner ? details[index]?.data : undefined,
      error: details[index]?.error?.message }))} />}
    {runs.data?.length === 0 && <p>暂无研究记录。</p>}
  </section>
}
