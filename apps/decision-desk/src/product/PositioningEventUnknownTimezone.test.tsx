// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, positioningEventsSchema, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { PositioningEventCards } from './PositioningEventCards'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
beforeEach(() => vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'fixture-owner', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
afterEach(() => vi.restoreAllMocks())
const minutes: PositioningEvent = { event_key: 'fomc_minutes:2026-12-30:release:US', family: 'fomc_minutes', title: 'FOMC会议纪要', phase: null,
  time_precision: 'date', scheduled_at: null, scheduled_date: '2026-12-30', source_timezone: null, jurisdiction: 'US',
  known_at: '2026-11-04T19:58:08Z', source_url: 'https://www.federalreserve.gov/newsevents/2026-december.htm',
  grade: null, requested_grade: 'A', card_state: 'calendar_only', due_at: null,
  consensus_value: null, consensus_status: 'expected_unknown', probabilities: null, scenarios: [],
  volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: { status: 'phase_not_measured' } },
  dvol: null, crowding: null, protective_guidance: '方向未知。', gaps: ['phase_measurement_unavailable', 'source_timezone_unconfirmed'] }
const election: PositioningEvent = { ...minutes, event_key: 'election:date', family: 'us_federal_election', title: '美国联邦选举', phase: 'voting' }
const response: PositioningEvents = { schema_version: 'positioning-events.v1', as_of: '2026-11-05T00:00:00Z', catalog: [], events: [minutes, election], uncovered_families: [] }
async function view(check: (host: HTMLDivElement) => void) {
  vi.spyOn(positioningEventsApi, 'read').mockResolvedValue(positioningEventsSchema.parse(response))
  const host = document.createElement('div'), root = createRoot(host), client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 25)) })
    check(host)
  } finally { await act(async () => root.unmount()); client.clear() }
}
it('普通US无TZ纪要显示来源精度未知，不继承全国选举日期或投票解释', async () => {
  await view(host => {
    const text = host.querySelector('article[aria-label="FOMC会议纪要"]')!.textContent!
    expect(text).toContain('2026-12-30')
    expect(text).toContain('官方日期；来源时区与精确发布时间尚未核实')
    expect(text).toContain('按保守日期范围保留，不代表事件阶段仍在进行。')
    expect(text).not.toContain('美国各地当地日期')
    expect(text).not.toContain('无统一北京时间')
    expect(text).not.toContain('投票或结果阶段')
    expect(text).toContain('实测等级 未知')
    expect(text).toContain('0 个可用历史样本')
    expect(text).not.toContain('19:00')
  })
})
it('选举无TZ日期保留原全国日期和投票结果边界解释', async () => {
  await view(host => {
    const text = host.querySelector('article[aria-label="美国联邦选举"]')!.textContent!
    expect(text).toContain('美国各地当地日期，无统一北京时间')
    expect(text).toContain('按保守日期范围保留，不代表投票或结果阶段仍在进行。')
    expect(text).not.toContain('官方日期；来源时区与精确发布时间尚未核实')
  })
})
