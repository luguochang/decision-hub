import { useEffect, useState, useSyncExternalStore } from 'react'
import { ReportController } from '../api/reportController'
import { isReportId } from '../api/report'
import ReportContent from '../components/reportContent'

export default function ReportPage({ reportId = '' }: { reportId?: string }) {
  const [controller] = useState(() => new ReportController(reportId))
  const view = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot)
  useEffect(() => { void controller.load(reportId); return () => controller.dispose() }, [controller, reportId])
  const current = view.reportId === reportId
  if (current && view.report?.report_id === reportId) return <ReportContent report={view.report} />
  return <section className="report-page"><div className="report-toolbar"><a href="/">← 返回研究工作台</a></div>
    <div className="panel report-loading" aria-live="polite"><p className="eyebrow">RESEARCH REPORT</p>
      <h1>{!current || view.loading ? '正在读取研究报告' : view.notFound ? '尚无可读取的报告' : '报告读取失败'}</h1>
      {current && view.error ? <p role="alert">{view.error}</p> : <p>正在核对报告身份与已发布内容。</p>}
      <code>{reportId}</code>{isReportId(reportId) && current && !view.loading && <button className="text-button" type="button" onClick={() => { void controller.load(reportId) }}>重新读取</button>}
    </div></section>
}
