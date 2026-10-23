import { describe, expect, it } from 'vitest'
import { getReport, parseReport, reportExportUrl, safeSourceUrl } from './report'
import { reportFixture, reportIdFixture as id } from './reportFixture'
import { decimal, timeKey, timestamp } from './reportValidation'

function altered(path: string, value: unknown): unknown {
  const result = structuredClone(reportFixture()) as unknown as Record<string, unknown>
  const names = path.split('.')
  let current = result
  for (const name of names.slice(0, -1)) current = current[name] as Record<string, unknown>
  current[names.at(-1)!] = value
  return result
}

describe('报告业务契约', () => {
  it('保留价格字符串与未知指标，使用真实五字段来源metadata', () => {
    const result = parseReport(reportFixture(), id)
    expect(result.plan.reference_price).toBe('100.00000001')
    expect(result.plan.expected_value).toBeNull()
    expect(result.plan.forecast.probabilities).toEqual({ up: .4, down: .2, neutral: .4 })
    expect(result.sources[0].content_sha256).toBe('b'.repeat(64))
  })
  it.each([
    ['report_id', 'report-' + 'b'.repeat(64)], ['plan.run_id', 'foreign'], ['evidence.symbol', 'ETH-USDT-PERP'],
    ['as_of', '2026-01-01T00:00:00'], ['plan.forecast.probabilities', { up: .8, down: .5, neutral: 0 }],
    ['plan.forecast.probabilities.up', true], ['plan.forecast.probabilities.down', NaN],
    ['plan.reference_price', 100], ['plan.expected_value', undefined], ['plan.expected_value', 0],
    ['plan.costs.policy.taker_entry_rate', undefined], ['plan.funding.settlement_count', -1],
    ['plan.costs.quote.symbol', 'ETH-USDT-PERP'],
    ['review.verdict', 'revise'], ['review.summary', ' '], ['sources', []],
    ['sources.0.known_at', '2026-01-01T00:00:00Z'], ['sources.0.source_id', 'foreign'],
  ])('拒绝错身份、坏概率、缺字段和伪成功 %s', (path, value) => {
    expect(() => parseReport(altered(path as string, value), id)).toThrow('报告内容')
  })
  it('大Decimal保留原文，微秒边界不经毫秒截断，非法日历日期拒绝', () => {
    const raw = '12345678901234567890.1234500'
    expect(decimal(raw, true)).toBe(raw)
    expect(decimal('1e1000', true)).toBe('1e1000')
    expect(timeKey(timestamp('2026-01-01T00:00:00.000001Z'))).toBeLessThan(timeKey(timestamp('2026-01-01T00:00:00.000002Z')))
    expect(() => timestamp('2026-02-30T00:00:00Z')).toThrow('报告内容')
    expect(() => decimal('NaN')).toThrow('报告内容')
  })
  it('只GET一次，404和网络错误保持中文且不泄漏异常内容', async () => {
    let calls = 0
    const fetcher: typeof fetch = async () => { calls++; return new Response('{}', { status: 404 }) }
    await expect(getReport(id, { fetcher })).rejects.toMatchObject({ status: 404 })
    expect(calls).toBe(1)
    await expect(getReport(id, { fetcher: async () => { throw Error('token=secret') } })).rejects.toThrow('暂时无法读取')
  })
  it('导出与来源链接仅允许明确安全目标', () => {
    expect(reportExportUrl(id, 'json')).toBe(`/api/v3/reports/${id}/json`)
    expect(reportExportUrl(id, 'html')).toBe(`/api/v3/reports/${id}/html`)
    expect(safeSourceUrl('javascript:alert(1)')).toBeNull()
    expect(safeSourceUrl('feature-store://source')).toBeNull()
    expect(safeSourceUrl('https://user:secret@example.org')).toBeNull()
    expect(safeSourceUrl('https://example.org/source')).toBe('https://example.org/source')
  })
})
