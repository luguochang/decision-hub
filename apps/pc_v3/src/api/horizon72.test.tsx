import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { parseProgress, requestResearch, type ResearchSubmission } from './research'
import { pendingFromSearch, ResearchController } from './researchController'
import { parseReport } from './report'
import { reportIdFixture } from './reportFixture'
import { longReportFixture } from './reportLongFixture'
import ResearchPage from '../pages/ResearchPage'
import ResearchStatus from '../components/ResearchStatus'
import ReportContent from '../components/reportContent'

const id = 'f0239a84-c654-459c-abcd-39e387c89734'
const body = { request_id: id, symbol: 'ETH-USDT-PERP', horizon: '72h' } as const
const progress = { ...body, status: 'settled', created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z', error_code: null, error_reason: null, run: null, report_id: null } as const

describe('72h期限身份', () => {
  it('72h原参数只提交一次，URL刷新只GET同UUID，不替换24h', async () => {
    const saved: (ResearchSubmission | null)[] = [], sent: unknown[] = []
    const fetcher: typeof fetch = async (_url, init) => { sent.push(JSON.parse(String(init?.body))); return new Response(JSON.stringify(progress), { status: 202 }) }
    const controller = new ResearchController({ createId: () => id, remember: value => saved.push(value),
      post: value => requestResearch(value, { fetcher }), get: async () => progress })
    await controller.submit('ETH-USDT-PERP', '72h')
    expect(saved).toEqual([body]); expect(sent).toEqual([body]); controller.dispose()
    const pending = pendingFromSearch(`?request=${id}&symbol=ETH-USDT-PERP&horizon=72h`)
    expect(pending).toEqual(body)
    const restored = new ResearchController({ initialId: id, initialPending: pending,
      post: value => requestResearch(value, { fetcher }), get: async () => progress })
    await restored.start(); expect(sent).toHaveLength(1); restored.dispose()
    expect(() => parseProgress({ ...progress, horizon: '48h' }, id)).toThrow('响应格式')
    expect(pendingFromSearch(`?request=${id}&symbol=ETH-USDT-PERP&horizon=48h`)).toBeNull()
  })
  it('选择与实际收取进度均展示72h，不误用4h或24h', () => {
    const html = renderToStaticMarkup(<ResearchPage />)
    for (const horizon of ['4', '24', '72']) expect(html).toMatch(new RegExp(`<option value="${horizon}h"[^>]*>${horizon} 小时</option>`))
    const status = renderToStaticMarkup(<ResearchStatus progress={{ ...parseProgress(progress, id), status: 'active' }} />)
    expect(status).toContain('ETH · 72h</span>')
    expect(status).not.toContain('ETH · 4h</span>')
    expect(status).not.toContain('ETH · 24h</span>')
  })
  it('恢复原72h URL时表单和页头即显示原期限，不能闪回默认4h', () => {
    vi.stubGlobal('window', { location: { search: `?request=${id}&symbol=ETH-USDT-PERP&horizon=72h` } })
    try {
      const html = renderToStaticMarkup(<ResearchPage />)
      expect(html).toContain('<option value="72h" selected="">72 小时</option>')
      expect(html).toContain('72h 研究</span>')
      expect(html).toContain(id)
    } finally { vi.unstubAllGlobals() }
  })
})

describe('72h报告窗口', () => {
  it('72h独立目标跨三天、小时与资金费均72h，分钟仍4h且UTC周末仅声明已知时钟', () => {
    const result = parseReport(longReportFixture('72h'), reportIdFixture)
    const context = result.plan.forecast.long_window!
    expect(result.horizon).toBe('72h'); expect(result.plan.schema_version).toBe(3)
    expect(result.target_end).toBe('2026-01-04T00:00:00Z')
    expect(context.hourly_window_start).toBe('2025-12-29T00:00:00Z')
    expect(context.funding_window_start).toBe('2025-12-29T00:00:00Z')
    expect(context.minute_window_start).toBe('2025-12-31T20:00:00Z')
    const html = renderToStaticMarkup(<ReportContent report={result} />)
    for (const value of ['72 小时研究报告', '2026/01/04 08:00:00', '小时行情：最近 72 小时', '资金费历史：最近 72 小时', '分钟行情：最近 4 小时', '目标闭区间触及周末', '周末影响未知', '事件重叠未知', '流动性未测量']) expect(html).toContain(value)
    expect(html).not.toContain('· 24 小时研究报告')
  })
  it.each(['hourly_window_start', 'funding_window_start'])('不能把72h的%s伪装为24h窗口，即使manifest和materials同改', field => {
    const raw = longReportFixture('72h'), forecast = (raw.plan as Record<string, unknown>).forecast as Record<string, unknown>
    for (const holder of ['materials', 'input_manifest']) ((forecast[holder] as Record<string, unknown>).long_window as Record<string, unknown>)[field] = '2025-12-31T00:00:00Z'
    expect(() => parseReport(raw, reportIdFixture)).toThrow('报告内容')
  })
  it('期限和目标不能仅改报告外壳，非标准48h仍拒绝', () => {
    const raw = longReportFixture('72h')
    expect(() => parseReport({ ...raw, horizon: '48h' }, reportIdFixture)).toThrow('报告内容')
    expect(() => parseReport({ ...raw, target_end: '2026-01-02T00:00:00Z' }, reportIdFixture)).toThrow('报告内容')
  })
})
