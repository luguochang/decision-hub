import type { ResearchProgress } from '../api/research'
import { isReportId } from '../api/report'

const stages: Record<string, string> = {
  prepare: '准备输入', evidence: '证据研究', forecast: '概率预测', plan: '交易计划',
  review: '独立审核', publish: '发布', done: '已结束', failed: '失败',
}
const reasons: Record<string, string> = {
  runtime_not_configured: '研究执行环境尚未配置，正在等待接入。',
  stage_handler_missing: '当前阶段能力尚未接入，已保留实际研究进度。',
  stage_paused: '研究已暂停在当前阶段，等待明确恢复。',
  run_busy: '已有进程正在执行此研究，等待原进程结束后恢复。',
  input_collection_failed: '输入收取失败，本次请求已停止，不会自动重跑。',
  research_failed: '研究执行失败，本次请求已停止，不会自动重跑。',
  research_cancelled: '研究已取消，不会自动重跑。',
  run_identity_mismatch: '请求参数与已保存研究不一致，本次调度已停止。',
}

export function beijingTime(value: string): string {
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric',
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).format(new Date(value))
}

function title(progress: ResearchProgress): string {
  if (progress.run?.state === 'cancelled') return '研究已取消'
  if (progress.error_code || progress.run?.state === 'failed') return '研究未完成'
  if (progress.run?.state === 'published') return '研究已发布'
  if (progress.status === 'waiting') return progress.run ? '等待阶段能力' : '等待执行环境'
  if (progress.status === 'settled') return '本次调度已结束'
  if (progress.run?.state === 'running') return '研究进行中'
  if (progress.status === 'active') return '正在收取输入'
  return '已受理，等待执行'
}

export default function ResearchStatus({ progress }: { progress: ResearchProgress }) {
  const run = progress.run
  const code = progress.error_code ?? run?.error_code
  return <div className="research-status" aria-live="polite">
    <div className="status-heading"><span className={`status-dot ${code ? 'failed' : progress.status}`} />
      <h3>{title(progress)}</h3><span className="status-label">{progress.symbol.startsWith('BTC') ? 'BTC' : 'ETH'} · {progress.horizon}</span>
    </div>
    <p className="status-explanation">{progress.error_reason
      ? reasons[progress.error_reason] ?? '本次请求已保存，请根据当前状态检查执行环境。'
      : '页面按实际状态更新。受理回执并不代表报告已经生成。'}</p>
    <dl className="progress-details">
      <div><dt>请求 ID</dt><dd className="request-id">{progress.request_id}</dd></div>
      <div><dt>当前阶段</dt><dd>{run?.stage ? stages[run.stage] : '尚未进入研究阶段'}</dd></div>
      <div><dt>受理时间 · 北京时间</dt><dd>{beijingTime(progress.created_at)}</dd></div>
      <div><dt>数据截止时间 · 北京时间</dt><dd>{run ? beijingTime(run.as_of) : '输入收取后冻结'}</dd></div>
      {code && <div><dt>失败码</dt><dd className="error-code">{code}</dd></div>}
    </dl>
    {progress.report_id && isReportId(progress.report_id) && run?.state === 'published' && run.stage === 'done'
      ? <a className="report-read-link" href={`/reports/${progress.report_id}`}>阅读研究报告 <span aria-hidden="true">↗</span></a>
      : <div className="report-notice"><span aria-hidden="true">◇</span> 尚无可读取的报告</div>}
  </div>
}
