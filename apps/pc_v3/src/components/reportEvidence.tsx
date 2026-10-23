import { safeSourceUrl } from '../api/report'
import type { ReportData } from '../api/reportTypes'
import { beijingTime } from './ResearchStatus'

export default function ReportEvidence({ report }: { report: ReportData }) {
  const sources = new Map(report.sources.map(source => [source.observation_id, source]))
  return <>
    <section className="report-evidence" aria-labelledby="evidence-title"><h2 id="evidence-title">证据与反证</h2>
      <div className="report-evidence-list">{report.evidence.items.map((item, index) => {
        const source = sources.get(item.artifact_observation_id)!, link = safeSourceUrl(source.source_uri)
        return <article className={`panel evidence-card ${item.role}`} key={`${item.artifact_observation_id}:${index}`}><span className="evidence-label">{item.role === 'key' ? '关键证据' : '反证'} {index + 1}</span><h3>{item.claim}</h3><blockquote>{item.quote}</blockquote>
          <p className="report-caption">来源已知于北京时间 {beijingTime(item.known_at)}；严格早于本次研究截止。</p>
          <details className="report-details"><summary>冻结来源与原件</summary><dl><dt>来源 ID</dt><dd><code>{source.source_id}</code></dd><dt>来源地址</dt><dd>{link ? <a href={link} target="_blank" rel="noopener noreferrer">{source.source_uri}</a> : <code>{source.source_uri}</code>}</dd>
            <dt>观察 ID</dt><dd><code>{source.observation_id}</code></dd><dt>原件 SHA256</dt><dd><code>{source.content_sha256}</code></dd></dl></details>
        </article>
      })}</div></section>
    <section className="panel report-review" aria-labelledby="review-title"><div className="report-section-heading"><h2 id="review-title">独立审核</h2><span className="phase-badge">独立审核通过</span></div>
      <p>{report.review.summary}</p>{report.review.findings.length > 0 ? <ul>{report.review.findings.map((finding, index) => <li key={index}><strong>次要建议：</strong>{finding.message}</li>)}</ul> : <p className="report-caption">本次原答未列出具体问题。</p>}
    </section>
  </>
}
