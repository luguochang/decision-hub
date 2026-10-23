import type { ReportData } from '../api/reportTypes'
import ReportOverview from './reportOverview'
import ReportPlans from './reportPlans'
import ReportEvidence from './reportEvidence'

export default function ReportContent({ report }: { report: ReportData }) {
  return <div className="report-page"><ReportOverview report={report} /><ReportPlans plan={report.plan} /><ReportEvidence report={report} /></div>
}
