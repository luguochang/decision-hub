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
  it('高精度原文按HALF_EVEN显示且小值不归零，完整精度仍可审计', () => {
    const report = parseReport(reportFixture(), id)
    const entry = '9007199254740993.125', tiny = '0.000000000000000000000001'
    const gross = '-1.23456650000000000000000000000000000000000000000000000000'
    report.plan.reference_price = entry
    report.plan.long.entry_price = entry
    report.plan.long.stop_price = '1.015'
    report.plan.long.target_price = tiny
    const stop = report.plan.long.stop_scenario!
    Object.assign(stop, { gross_return: gross, taker_cost: tiny, signed_funding_estimate: '-1.2345675', net_return: '9.9999995' })
    const html = renderToStaticMarkup(<ReportContent report={report} />)
    for (const display of ['9,007,199,254,740,993.12', '<dd>1.02</dd>', `<dd>${tiny}</dd>`,
      '<td>-1.234566</td>', `<td>${tiny}</td>`, '<td>-1.234568</td>', '<td>10.000000</td>']) expect(html).toContain(display)
    expect(html).toContain('<summary>查看原始价格与情景精度</summary>')
    expect(html).toContain('<summary>原始参考价</summary>')
    for (const raw of [entry, gross, '-1.2345675', '9.9999995']) expect(html).toContain(raw)
    expect(report.plan.reference_price).toBe(entry)
    expect(stop.gross_return).toBe(gross)
  })
})
