// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { PositioningEventCards } from './PositioningEventCards'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
beforeEach(() => vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'fixture-owner', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
afterEach(() => vi.restoreAllMocks())
const vote: PositioningEvent = { event_key: 'election:date', family: 'us_federal_election', title: '美国投票日边界', phase: 'voting',
  time_precision: 'date', scheduled_at: null, scheduled_date: '2026-11-03', source_timezone: null, jurisdiction: 'US',
  known_at: '2026-11-01T00:00:00Z', source_url: 'https://www.fec.gov/', grade: null, requested_grade: 'S', card_state: 'calendar_only', due_at: null,
  consensus_value: null, consensus_status: 'expected_unknown', probabilities: null, scenarios: [],
  volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null,
  protective_guidance: '方向概率未知', gaps: [] }

async function readScope(event: PositioningEvent, asOf: string, scope: 'upcoming' | 'history') {
  vi.spyOn(positioningEventsApi, 'read').mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: asOf, events: [event], catalog: [], uncovered_families: [] } as PositioningEvents)
  const host = document.createElement('div'), root = createRoot(host)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards scope={scope} /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
    return { visible: Boolean(host.querySelector(`article[aria-label="${event.title}"]`)), text: host.textContent ?? '' }
  } finally { await act(async () => root.unmount()); client.clear() }
}

it.each(['2026-11-04T01:00:00Z', '2026-11-04T18:00:00Z', '2026-11-04T23:59:59.999Z', '2026-11-05T00:00:00Z'])(
  '无统一TZ的US日期在保守可见结束前及等号%s仍保留，且不声称投票仍进行', async asOf => {
    const upcoming = await readScope(vote, asOf, 'upcoming'), history = await readScope(vote, asOf, 'history')
    expect(upcoming.visible).toBe(true)
    expect(history.visible).toBe(false)
    expect(upcoming.text).toContain('按保守日期范围保留，不代表投票或结果阶段仍在进行')
  })

it('保守可见结束之后才归历史，不把保留范围伪造为精确全国结束', async () => {
  expect((await readScope(vote, '2026-11-05T00:00:00.001Z', 'upcoming')).visible).toBe(false)
  expect((await readScope(vote, '2026-11-05T00:00:00.001Z', 'history')).visible).toBe(true)
})

it('带来源TZ日期仍按当地日期判断，不采用US保守缺省范围', async () => {
  const event = { ...vote, event_key: 'local-date', title: '纽约日期边界', source_timezone: 'America/New_York', jurisdiction: 'US-NY' }
  expect((await readScope(event, '2026-11-04T01:00:00Z', 'upcoming')).visible).toBe(true)
  expect((await readScope(event, '2026-11-04T06:00:00Z', 'upcoming')).visible).toBe(false)
  expect((await readScope(event, '2026-11-04T06:00:00Z', 'history')).visible).toBe(true)
})

it('开放窗口保留且精确时刻继续正常分类', async () => {
  const window: PositioningEvent = { ...vote, event_key: 'open-window', title: '结束未知窗口', time_precision: 'window', scheduled_date: null,
    window_start_at: '2026-11-04T04:00:00Z', window_end_at: null, source_timezone: 'America/Los_Angeles', jurisdiction: 'US-CA', card_state: 'window_open' }
  expect((await readScope(window, '2026-11-06T00:00:00Z', 'upcoming')).visible).toBe(true)
  expect((await readScope(window, '2026-11-06T00:00:00Z', 'history')).visible).toBe(false)
  const exact: PositioningEvent = { ...vote, event_key: 'exact', title: '精确日程', time_precision: 'exact', scheduled_date: null,
    scheduled_at: '2026-11-05T01:00:00Z', source_timezone: 'UTC', card_state: 'not_due' }
  expect((await readScope(exact, '2026-11-05T00:00:00Z', 'upcoming')).visible).toBe(true)
  expect((await readScope(exact, '2026-11-05T02:00:00Z', 'history')).visible).toBe(true)
})
