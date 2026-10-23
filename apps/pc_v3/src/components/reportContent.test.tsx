import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import ReportContent from './reportContent'
import { parseReport } from '../api/report'
import { reportFixture, reportIdFixture as id } from '../api/reportFixture'

describe('报告业务阅读', () => {
  it('中文首屏与两侧/PAPER/未知指标/真实来源/导出完整展示', () => {
    const html = renderToStaticMarkup(<ReportContent report={parseReport(reportFixture(), id)} />)
    for (const value of ['BTC', '观望', '40.00%', '20.00%', '2026/01/01 08:00:00', '100.00000001',
      '重新研究并获得唯一占优方向', '做多候选', '做空候选', 'PAPER成本政策，非账户实测费率',
      '非实际仓位', '未建模', '未估计', '合成反证观点3', '原始合成引文3', '独立审核通过',
      `/api/v3/reports/${id}/json`, `/api/v3/reports/${id}/html`]) expect(html).toContain(value)
    expect(html).toContain('href="https://example.org/source"')
    expect(html).not.toContain('href="javascript:')
    expect(html).not.toContain('href="feature-store:')
    expect(html).not.toContain('校准完成')
  })
  it('React文本安全转义来源观点，不渲染外部HTML', () => {
    const raw = reportFixture()
    raw.evidence.items[0].quote = '<script>alert(1)</script>'
    const html = renderToStaticMarkup(<ReportContent report={parseReport(raw, id)} />)
    expect(html).toContain('&lt;script&gt;')
    expect(html).not.toContain('<script>')
  })
})
