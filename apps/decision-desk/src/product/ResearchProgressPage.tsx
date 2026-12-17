import { AssetBackLink, assetBackLabel, assetTime } from './assetFormat'
import { useQuery } from '@tanstack/react-query'
import { ResearchFocus, researchTitle } from './ResearchContext'
export { researchTitle } from './ResearchContext'
import { api } from '../api/client'
import { currentPreparationWaiting, preparationWaitingText } from '../research/technicalPresentation'
import type { ResearchRunView } from '../api/types'
import { useRunCommand } from '../research/useRunCommand'
import { RunCommandRecovery } from '../research/RunCommandRecovery'

const OWNER_ID = import.meta.env.VITE_OWNER_ID?.trim() || 'owner'

export const isResearchActive = (status: ResearchRunView['status']) => ['admitted', 'queued', 'researching', 'retry_wait'].includes(status)
export function researchTaskScene(status: string, reportAvailable: boolean) {
  if (['failed', 'cancelled'].includes(status)) return 'failed'
  if (['admitted', 'queued', 'running', 'researching', 'retry_wait'].includes(status)) return 'queued'
  return reportAvailable ? 'report' : 'queued'
}
const stages: Record<ResearchRunView['stage'], string> = {
  admission: '正在登记研究', planning: '正在制定研究计划', acquiring_evidence: '正在收集并核对证据', assessing_sufficiency: '正在检查证据缺口', synthesis: '正在整理研究结论', gate: '正在检查报告质量', monitoring: '正在安排后续复核', done: '正在核验并保存研究结果',
}
export function ResearchProgressPage({ runId, back, onNavigate }: { runId?: string; back?: string | null; onNavigate: (scene: string, params?: Record<string, string | undefined>) => void }) {
  const query = useQuery({ queryKey: ['research-progress', runId], queryFn: () => api.researchRun(runId!), enabled: Boolean(runId), retry: false, refetchInterval: (state) => state.state.data && !isResearchActive(state.state.data.run.status) ? false : 3_000 })
  const validBack = assetBackLabel(back ?? null) ? back : null
  const command = useRunCommand(runId, OWNER_ID, receipt => {
    void query.refetch()
    if (receipt.result.target_run_id) onNavigate('queued', { run: receipt.result.target_run_id, ...(validBack ? { back: validBack } : {}) })
  })
  const run = query.data?.run
  const preparationWaiting = !query.isError && currentPreparationWaiting(query.data) !== null
  const active = run && isResearchActive(run.status)
  const canStop = Boolean(active && !query.isError && run.run_id === runId && !command.busy && !command.locked)
  const failed = run && ['failed', 'cancelled', 'rejected'].includes(run.status)
  const title = !runId ? '链接缺少研究任务' : query.isError ? '最新进度暂时无法确认' : !run ? '正在读取研究进度' : run.status === 'cancelled' ? '本次研究已停止' : failed ? '本次研究未完成' : active ? preparationWaiting ? '等待恢复核对' : run.status === 'retry_wait' ? '正在等待重试' : ['admitted', 'queued'].includes(run.status) ? '研究正在排队' : stages[run.stage] : run.artifact_id ? '研究结果已保存' : '研究已结束，未生成报告'
  return <div className="content-wrap product-page research-task-page">
    <div className="product-heading"><div><span className="product-kicker">市场与宏观研究</span><h1>{title}</h1><p>{query.isError ? '连接恢复后才能确认当前状态，请勿重复提交研究。' : active ? '进度每 3 秒更新。可以离开此页，稍后从“研究”继续查看。' : '研究状态与报告以实际保存记录为准。'}</p></div><>{validBack ? <AssetBackLink back={validBack} /> : <button className="button secondary" onClick={() => onNavigate('research')}>返回研究列表</button>}<button className="button secondary" disabled={!runId || query.isFetching} onClick={() => void query.refetch()}>刷新进度</button></></div>
    {query.isError && <div className="product-notice danger" role="alert"><div><strong>暂时无法获取最新进度</strong><p>以下保留内容不代表任务仍在运行。请稍后重新读取或查看系统状态。</p><button className="button secondary" onClick={() => void query.refetch()}>重新连接</button></div></div>}
    {run && <section className="product-hero" aria-live="polite"><h2>{researchTitle(run, query.data?.research_focus)}</h2><ResearchFocus run={run} focus={query.data?.research_focus} /><p>{query.isError ? '下方保留最近一次读取的任务记录，不代表当前执行状态。' : active ? preparationWaiting ? preparationWaitingText : '系统正在核查来源、整理证据和生成报告；等待期间无需重复提交。' : failed ? '任务记录已保留，可查看原因后决定是否重试。' : !run.artifact_id ? '本次任务没有已保存报告，可查看任务记录与已取得的材料。' : run.status === 'research_only' || run.status === 'degraded' ? '结果存在适用限制，请先阅读报告中的证据缺口与注意事项。' : '打开报告查看结论、依据与后续关注事项。'}</p><div className="product-monitor"><div><span>已保留证据</span><strong>{query.data?.evidence.length ?? 0} 条</strong></div><div><span>工具调用</span><strong>{query.data?.total_tool_calls ?? 0} 次</strong></div><div><span>任务最近更新</span><strong>{assetTime(run.updated_at)}</strong><small>任务心跳不代表新增证据</small></div></div><div className="product-hero-foot"><button className="button primary" onClick={() => onNavigate(failed ? 'failed' : 'report', { run: run.run_id, ...(!failed && active ? { focus: 'sources' } : {}), ...(validBack ? { back: validBack } : {}) })}>{failed ? '查看原因与恢复' : active ? '查看已收集的证据' : run.artifact_id ? '阅读研究报告' : '查看任务记录'}</button>{active && <button className="button secondary" disabled={!canStop} onClick={() => { if (canStop) command.execute('cancel', '用户在研究进度页停止本次任务。') }}>{command.busy ? '正在核对操作…' : command.locked ? '请先核对原操作' : '停止本次研究'}</button>}<button className="button secondary" onClick={() => onNavigate('home')}>返回今日研究</button></div></section>}
    {runId && <RunCommandRecovery state={command} />}
  </div>
}
