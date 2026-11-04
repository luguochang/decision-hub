// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { PositioningEventCards } from './PositioningEventCards'

vi.mock('../api/positioningEvents', () => ({ positioningEventsApi: { read: vi.fn() } }))
beforeEach(() => vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'fixture-owner', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
afterEach(() => vi.restoreAllMocks())
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

it('shows the family title and protective unknown state for non-CPI cards', async () => {
  vi.mocked(positioningEventsApi.read).mockResolvedValue({ schema_version: 'positioning-events.v1',
    as_of: '2026-11-01T12:00:00Z', catalog: [], uncovered_families: ['cpi'], events: [
      { event_key: 'pce:fixture', family: 'pce', title: '美国 PCE 与个人收支', phase: null,
        scheduled_at: '2026-11-02T12:00:00Z', known_at: '2026-11-01T12:00:00Z', source_url: 'https://www.bea.gov/news/schedule',
        grade: null, requested_grade: 'S', card_state: 'volatility_only', due_at: '2026-10-30T12:00:00Z',
        consensus_value: null, consensus_status: 'expected_unknown', probabilities: null,
        scenarios: [], volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} },
        dvol: null, crowding: null, protective_guidance: '等待实际值与价格确认', gaps: ['expected_unknown'] }] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.createElement('div'), root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(r => setTimeout(r, 20)) })
    expect(host.textContent).toContain('美国 PCE 与个人收支')
    expect(host.textContent).toContain('预期未知')
    expect(host.textContent).toContain('等待实际值与价格确认')
    expect(host.querySelectorAll('table[aria-label="CPI 事前联合情景概率"]')).toHaveLength(0)
  } finally { await act(async () => root.unmount()); client.clear() }
})

const at = '2026-11-01T12:00:00Z'
const card = (id: string, state: PositioningEvent['card_state'] = 'volatility_only'): PositioningEvent => ({
  event_key: id, family: 'pce', title: `事件${id}`, phase: null, scheduled_at: state === 'not_due' ? '2026-11-12T12:00:00Z' : '2026-11-02T12:00:00Z',
  known_at: at, source_url: 'https://www.bea.gov/news/schedule', grade: null, requested_grade: 'S', card_state: state,
  due_at: '2026-10-30T12:00:00Z', consensus_value: null, consensus_status: 'expected_unknown', probabilities: null,
  scenarios: [], volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null,
  protective_guidance: '等待实际值与价格确认', gaps: [],
})
async function renderEvents(events: PositioningEvent[], verify: (host: HTMLDivElement) => void) {
  vi.mocked(positioningEventsApi.read).mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: at,
    events, catalog: [], uncovered_families: ['cpi'] } satisfies PositioningEvents)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  const host = document.createElement('div'), root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) }); verify(host)
  } finally { await act(async () => root.unmount()); client.clear() }
}
it('72小时内5张卡固定展开，59项远期保留在关闭的日程details且缺口计数常显', async () => {
  const events = [...Array.from({ length: 5 }, (_, i) => card(`near-${i}`)), ...Array.from({ length: 59 }, (_, i) => card(`far-${i}`, 'not_due'))]
  events[5].gaps = ['forecast_generation_failed']
  await renderEvents(events, host => {
    expect(host.querySelectorAll('[data-event-window="72h"] article')).toHaveLength(5)
    const future = host.querySelector<HTMLDetailsElement>('[data-event-window="future"]')
    expect(future).not.toBeNull(); expect(future!.open).toBe(false)
    expect(future!.querySelector('summary')?.textContent).toContain('59项')
    expect(future!.querySelectorAll('article')).toHaveLength(59)
    expect(host.querySelectorAll('article')).toHaveLength(64)
    expect(host.querySelector('[data-event-coverage-summary]')?.textContent).toContain('1项')
    expect(host.textContent).toContain('forecast_generation_failed')
    expect(host.textContent).toContain('日程覆盖缺口')
  })
})
it('事件卡展示当前BTC的DVOL和独立多空分位，并区分当前背景与冻结预测', async () => {
  const event = { ...card('context'), market_context: { as_of: at, status: 'available' as const, symbol: 'BTCUSDT' as const, dvol: 42.5,
    crowding: { long: 0.9, short: 0.8 }, source_url: 'https://www.deribit.com/', gaps: [] } }
  await renderEvents([event], host => {
    const context = host.querySelector('[data-event-market-context]')!
    expect(context).not.toBeNull()
    for (const text of ['当前BTC', '非事件冻结预测', '42.5', '多头拥挤度分位', '90%', '空头拥挤度分位', '80%', '监测时间']) expect(context.textContent).toContain(text)
    expect(context.querySelector('time')?.dateTime).toBe(at)
  })
})
it('当前背景缺失或陈旧不补零，旧响应的nullable字段仍可查看', async () => {
  const missing = { ...card('missing'), market_context: { as_of: null, status: 'unavailable' as const, symbol: 'BTCUSDT' as const,
    dvol: null, crowding: { long: null, short: null }, source_url: null, gaps: ['positioning_snapshot_missing'] } }
  const stale = { ...card('stale'), market_context: { ...missing.market_context, as_of: at, status: 'stale' as const, dvol: 35.5 } }
  const legacy = { ...card('legacy'), dvol: 41, crowding: 0.5 }
  await renderEvents([missing, stale, legacy], host => {
    const contexts = host.querySelectorAll('[data-event-market-context]')
    expect(contexts).toHaveLength(3)
    expect(contexts[0].textContent).toContain('未知'); expect(contexts[0].textContent).not.toContain('0%')
    expect(contexts[1].textContent).toContain('已陈旧'); expect(contexts[1].textContent).toContain('35.5')
    expect(contexts[2].textContent).toContain('旧版DVOL'); expect(contexts[2].textContent).toContain('41')
    expect(contexts[2].textContent).toContain('综合拥挤度'); expect(contexts[2].textContent).toContain('0.5')
  })
})

it('投票日期和开放计票窗口可见，未知概率与名单外覆盖缺项固定展示', async () => {
  const date = { ...card('election'), family: 'us_federal_election', title: '美国联邦选举', phase: 'voting',
    scheduled_at: null, due_at: null, scheduled_date: '2026-11-03', time_precision: 'date' as const,
    source_timezone: null, jurisdiction: 'US', card_state: 'calendar_only' as const,
    protective_guidance: '机制假设；方向概率未知', scenarios: [] }
  const window = { ...date, event_key: 'count:VA', phase: 'count_reporting', time_precision: 'window' as const,
    scheduled_date: null, source_timezone: 'America/New_York', jurisdiction: 'US-VA',
    window_start_at: '2026-11-04T00:00:00Z', window_end_at: null, card_state: 'window_open' as const }
  vi.mocked(positioningEventsApi.read).mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: at,
    events: [date, window], catalog: [], uncovered_families: [], coverage_audit: { status: 'incomplete', manifest_as_of: at,
      review_window: { start: '2026-11-01', end: '2026-12-31' }, missing_event_keys: ['outside:major'],
      unregistered_families: ['outside_family'], unreviewed_or_stale_sources: ['macro'], reasons: [] } })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  const host = document.createElement('div'), root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
    expect(host.textContent).toContain('美国各地当地日期')
    expect(host.textContent).toContain('无统一北京时间')
    expect(host.textContent).toContain('结束未知')
    expect(host.textContent).toContain('方向概率未知')
    const audit = host.querySelector('[data-independent-event-coverage]')!
    expect(audit.textContent).toContain('outside:major')
    expect(audit.textContent).toContain('outside_family')
    expect(audit.closest('details')).toBeNull()
    expect(host.querySelectorAll('article')).toHaveLength(2)
  } finally { await act(async () => root.unmount()); client.clear() }
})
