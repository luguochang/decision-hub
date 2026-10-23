import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { parseProgress, type ResearchSubmission } from './research'
import { pendingFromSearch, ResearchController } from './researchController'
import { parseReport } from './report'
import { reportIdFixture } from './reportFixture'
import { longReportFixture } from './reportLongFixture'
import ReportContent from '../components/reportContent'
import ResearchPage from '../pages/ResearchPage'

const id = 'b7e1e4da-4c48-4ad2-82df-78f9d721456a'
const progressFixture = { request_id: id, symbol: 'BTC-USDT-PERP', horizon: '4h', status: 'queued',
  created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z', error_code: null, error_reason: null, run: null, report_id: null } as const
const body = { request_id: id, symbol: 'BTC-USDT-PERP', horizon: '24h' } as const

describe('24h期限选择与恢复', () => {
  it('24h提交先保存原期限，刷新只GET，未声明期限仍拒绝', async () => {
    const sent: ResearchSubmission[] = [], saved: (ResearchSubmission | null)[] = []
    const progress = { ...progressFixture, ...body, status: 'settled' } as const
    const controller = new ResearchController({ createId: () => id, remember: value => saved.push(value),
      post: async value => { sent.push(value); return progress }, get: async () => progress })
    await controller.submit('BTC-USDT-PERP', '24h')
    expect(saved).toEqual([body]); expect(sent).toEqual([body]); controller.dispose()
    expect(pendingFromSearch(`?request=${id}&symbol=BTC-USDT-PERP&horizon=24h`)).toEqual(body)
    expect(pendingFromSearch(`?request=${id}&symbol=BTC-USDT-PERP&horizon=48h`)).toBeNull()
    expect(parseProgress(progress, id).horizon).toBe('24h')
    expect(() => parseProgress({ ...progress, horizon: '48h' }, id)).toThrow('响应格式')
    const restored = new ResearchController({ initialId: id, initialPending: body,
      post: async value => { sent.push(value); return progress }, get: async () => progress })
    await restored.start(); expect(sent).toHaveLength(1); restored.dispose()
  })
  it('界面保持24h可选，不暴露未声明期限', () => {
    const html = renderToStaticMarkup(<ResearchPage />)
    expect(html).toContain('<option value="24h">24 小时</option>')
    expect(html).not.toContain('<option value="48h">')
    expect(html).not.toContain('id="horizon" disabled')
  })
})

describe('24h报告窗口和未知边界', () => {
  it('标题和截止跨日，保留真实窗口、UTC周末与未知事项', () => {
    const report = parseReport(longReportFixture(), reportIdFixture)
    expect(report.horizon).toBe('24h')
    const html = renderToStaticMarkup(<ReportContent report={report} />)
    for (const value of ['24 小时研究报告', '2026/01/02 08:00:00', '最近 4 小时', '最近 24 小时', 'UTC 周末', '不触及', '事件重叠未知', '日历未接入', '流动性未测量', '周末影响未知']) expect(html).toContain(value)
    expect(html).not.toContain('· 4 小时研究报告')
  })
  it('UTC闭区间恰好截止周六00:00也触及周末，不能按北京时间猜测', () => {
    function nextDay(value: unknown): unknown {
      if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(value)) return new Date(Date.parse(value) + 86_400_000).toISOString()
      if (Array.isArray(value)) return value.map(nextDay)
      if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, nextDay(item)]))
      return value
    }
    const raw = nextDay(longReportFixture()) as Record<string, unknown>, forecast = (raw.plan as Record<string, unknown>).forecast as Record<string, unknown>
    for (const holder of ['materials', 'input_manifest']) ((forecast[holder] as Record<string, unknown>).long_window as Record<string, unknown>).crosses_utc_weekend = true
    const report = parseReport(raw, reportIdFixture)
    expect(report.target_end).toBe('2026-01-03T00:00:00.000Z')
    expect(renderToStaticMarkup(<ReportContent report={report} />)).toContain('目标闭区间触及周末')
    const changed = (forecast.materials as Record<string, unknown>).long_window as Record<string, unknown>
    changed.crosses_utc_weekend = false
    expect(() => parseReport(raw, reportIdFixture)).toThrow('报告内容')
  })
  it.each(['target_end', 'minute_window_start', 'crosses_utc_weekend', 'calendar_coverage', 'event_overlap', 'liquidity', 'weekend_impact', 'schema_version'])('拒绝同源材料被改动 %s', key => {
    const raw = longReportFixture(), forecast = (raw.plan as Record<string, unknown>).forecast as Record<string, unknown>
    for (const holder of ['materials', 'input_manifest']) {
      const context = (forecast[holder] as Record<string, unknown>).long_window as Record<string, unknown>
      context[key] = key === 'crosses_utc_weekend' ? true : key === 'schema_version' ? true : 'none'
    }
    expect(() => parseReport(raw, reportIdFixture)).toThrow('报告内容')
  })
  it('旧版本不能冒充长周期，缺context或材料指纹不一致拒绝', () => {
    for (const kind of ['version', 'missing', 'sha', 'different']) {
      const raw = longReportFixture(), plan = raw.plan as Record<string, unknown>, forecast = plan.forecast as Record<string, unknown>
      if (kind === 'version') plan.schema_version = 2
      else if (kind === 'missing') delete forecast.materials
      else if (kind === 'sha') (forecast.input_manifest as Record<string, unknown>).long_window_sha256 = 'b'.repeat(64)
      else ((forecast.materials as Record<string, unknown>).long_window as Record<string, unknown>).run_id = 'foreign'
      expect(() => parseReport(raw, reportIdFixture)).toThrow('报告内容')
    }
  })
})
