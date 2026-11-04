// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { PositioningEventCards } from './PositioningEventCards'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
beforeEach(() => vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'fixture', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
afterEach(() => vi.restoreAllMocks())
async function visible(scope: 'upcoming' | 'history', asOf: string) {
  const event = { event_key: 'ecb:date', family: 'ecb', title: '欧洲央行日期', phase: 'policy_meeting',
    time_precision: 'date', scheduled_at: null, scheduled_date: '2026-12-17', scheduled_end_date: '2026-12-18',
    source_timezone: null, jurisdiction: 'EA', known_at: '2026-11-05T00:00:00Z', source_url: 'https://www.ecb.europa.eu/',
    grade: null, requested_grade: 'A', card_state: 'calendar_only', due_at: null, consensus_value: null,
    consensus_status: 'expected_unknown', probabilities: null, scenarios: [], volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} },
    dvol: null, crowding: null, protective_guidance: '方向概率未知', gaps: [] } as PositioningEvent
  vi.spyOn(positioningEventsApi, 'read').mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: asOf,
    events: [event], catalog: [], uncovered_families: [] } as PositioningEvents)
  const host = document.createElement('div'), root = createRoot(host), client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards scope={scope} /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
    return { shown: Boolean(host.querySelector('article')), text: host.textContent ?? '' }
  } finally { await act(async () => root.unmount()); client.clear() }
}
it.each(['2026-12-19T01:00:00Z', '2026-12-20T00:00:00Z'])('EA未知时区保留日期范围至D+2边界%s', async asOf => {
  const value = await visible('upcoming', asOf)
  expect(value.shown).toBe(true)
  expect((await visible('history', asOf)).shown).toBe(false)
  expect(value.text).toContain('来源时区与精确发布时间尚未核实')
  expect(value.text).toContain('按保守日期范围保留，不代表事件阶段仍在进行')
  expect(value.text).not.toContain('美国各地')
  expect(value.text).not.toContain('Europe/Berlin')
})
it('EA保守日期范围结束之后才移入历史', async () => {
  expect((await visible('upcoming', '2026-12-20T00:00:00.001Z')).shown).toBe(false)
  expect((await visible('history', '2026-12-20T00:00:00.001Z')).shown).toBe(true)
})
