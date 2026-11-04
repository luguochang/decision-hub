// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { PositioningEventCards } from './PositioningEventCards'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
afterEach(() => vi.restoreAllMocks())
it('大量远期日期卡保留全部记录，同时72小时段在日期组之前', async () => {
  vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'fixture', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' })
  const common = { family: 'ecb', phase: 'policy_meeting', known_at: '2026-11-05T00:00:00Z', source_url: 'https://www.ecb.europa.eu/',
    grade: null, requested_grade: 'A', due_at: null, consensus_value: null, consensus_status: 'expected_unknown', probabilities: null, scenarios: [],
    volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null, protective_guidance: '方向未知', gaps: [] }
  const dates = Array.from({ length: 36 }, (_, index) => ({ ...common, event_key: `ecb:date:${index}`, title: `远期日期${index}`,
    scheduled_at: null, time_precision: 'date', scheduled_date: index < 18 ? '2027-01-01' : '2028-01-01', source_timezone: null,
    jurisdiction: 'EA', card_state: 'calendar_only' } as PositioningEvent))
  const near = { ...common, event_key: 'nfp:near', title: '近期NFP', family: 'nfp', scheduled_at: '2026-11-06T13:30:00Z',
    time_precision: 'exact', card_state: 'volatility_only' } as PositioningEvent
  vi.spyOn(positioningEventsApi, 'read').mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: common.known_at,
    catalog: [], events: [...dates, near], uncovered_families: [] } as PositioningEvents)
  const host = document.createElement('div'), root = createRoot(host), client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 25)) })
    const imminent = host.querySelector('[data-event-window="72h"]')!, calendar = host.querySelector('[data-event-window="calendar"]')!
    expect(imminent.compareDocumentPosition(calendar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(imminent.querySelectorAll('article')).toHaveLength(1)
    expect(imminent.textContent).toContain('近期NFP')
    expect(calendar.querySelectorAll('article')).toHaveLength(36)
    expect(host.querySelectorAll('article')).toHaveLength(37)
    expect(host.textContent).toContain('远期日期35')
  } finally { await act(async () => root.unmount()); client.clear() }
})
