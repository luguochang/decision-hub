// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { PositioningEventCards } from './PositioningEventCards'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
afterEach(() => vi.restoreAllMocks())
const release: PositioningEvent = { event_key: 'nvda:release', family: 'mega_earnings', title: 'NVDA', phase: 'earnings_release',
  time_precision: 'date', scheduled_at: null, scheduled_date: '2026-11-17', scheduled_end_date: null,
  source_timezone: 'America/Los_Angeles', jurisdiction: 'US-NVDA', timing_detail: { kind: 'approximate_local_time', local_time: '13:20' },
  known_at: '2026-11-05T00:00:00Z', source_url: 'https://investor.nvidia.com/', grade: null, requested_grade: 'A', card_state: 'calendar_only',
  due_at: null, consensus_value: null, consensus_status: 'expected_unknown', probabilities: null, scenarios: [],
  volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null,
  protective_guidance: '阶段未测，方向未知', gaps: ['phase_measurement_unavailable'] }
async function view(events: PositioningEvent[], asOf: string, scope: 'all' | 'upcoming' | 'history', check: (host: HTMLDivElement) => void) {
  vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'fixture', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' })
  vi.spyOn(positioningEventsApi, 'read').mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: asOf,
    events, catalog: [], uncovered_families: [] } satisfies PositioningEvents)
  const host = document.createElement('div'), root = createRoot(host), client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards scope={scope} /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) }); check(host)
  } finally { await act(async () => root.unmount()); client.clear() }
}
it('显示官方约数和评论的先后关系，不给精确UTC/北京时间', async () => {
  const comment: PositioningEvent = { ...release, event_key: 'nvda:comment', phase: 'written_commentary', timing_detail: { kind: 'after_stage', event_key: release.event_key } }
  await view([release, comment], '2026-11-05T00:00:00Z', 'all', host => {
    expect(host.textContent).toContain('约13:20')
    expect(host.textContent).toContain('精确公布时刻未知')
    expect(host.textContent).toContain('紧接业绩公开，没有独立公布时刻')
    expect(host.textContent).not.toContain('21:20')
    expect(host.querySelectorAll('article')).toHaveLength(2)
  })
})
it.each([['2026-12-18T14:59:59Z', 'upcoming'], ['2026-12-18T15:00:00Z', 'history']] as const)('BOJ含末日按东京日期分类 %s %s', async (asOf, scope) => {
  const meeting: PositioningEvent = { ...release, family: 'boj', title: 'BOJ', phase: 'policy_meeting', timing_detail: null,
    scheduled_date: '2026-12-17', scheduled_end_date: '2026-12-18', source_timezone: 'Asia/Tokyo', jurisdiction: 'JP' }
  await view([meeting], asOf, scope, host => {
    expect(host.querySelectorAll('article')).toHaveLength(1)
    expect(host.textContent).toContain('2026-12-17至2026-12-18')
    expect(host.textContent).toContain('日本当地日期')
    expect(host.textContent).toContain('决议时刻未知')
  })
})
