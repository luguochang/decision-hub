// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { DesignStatePage } from '../DesignStatePage'
import { api } from '../api/client'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { PositioningEventCards } from './PositioningEventCards'
import { ProductPages } from './ProductPages'

vi.mock('./EventPrevisionPanel', () => ({ EventPrevisionPanel: () => <section aria-label="原事件预判">原事件预判</section> }))
vi.mock('./ResearchMarketPanel', () => ({ ResearchMarketPanel: () => <section>原市场范围</section> }))
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const sessionKey = 'decision-hub:settings-session.v1'
const pair = (owner = 'owner-A') => { sessionStorage.setItem(sessionKey, JSON.stringify({ owner_id: owner, csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' })); window.dispatchEvent(new Event('decision-hub-settings-session-changed')) }
const at = '2026-11-05T00:00:00.001Z'
const vote: PositioningEvent = { event_key: 'election:date', family: 'us_federal_election', title: '美国联邦选举', phase: 'voting',
  time_precision: 'date', scheduled_at: null, scheduled_date: '2026-11-03', source_timezone: null, jurisdiction: 'US',
  known_at: at, source_url: 'https://www.fec.gov/', grade: null, requested_grade: 'S', card_state: 'calendar_only', due_at: null,
  consensus_value: null, consensus_status: 'expected_unknown', probabilities: null, scenarios: [],
  volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null,
  protective_guidance: '机制假设；方向概率未知', gaps: [] }
const count: PositioningEvent = { ...vote, event_key: 'election:count', phase: 'count_reporting', time_precision: 'window',
  scheduled_date: null, jurisdiction: 'US-CA', source_timezone: 'America/Los_Angeles', window_start_at: '2026-11-04T04:00:00Z', window_end_at: null, card_state: 'window_open' }
const response: PositioningEvents = { schema_version: 'positioning-events.v1', as_of: at, catalog: [], events: [vote, count], uncovered_families: [],
  coverage_audit: { status: 'incomplete', manifest_as_of: at, review_window: { start: '2026-11-01', end: '2026-12-31' },
    missing_event_keys: ['outside:fixture'], unregistered_families: [], unreviewed_or_stale_sources: ['macro_monetary'], reasons: [] } }
beforeEach(() => {
  sessionStorage.clear()
  vi.spyOn(api, 'operations').mockImplementation(() => new Promise<never>(() => undefined))
  vi.spyOn(api, 'macroEvents').mockResolvedValue([])
  vi.spyOn(api, 'macroEventsPage').mockResolvedValue({ items: [], total: 0 } as unknown as Awaited<ReturnType<typeof api.macroEventsPage>>)
  vi.spyOn(api, 'macroEventFamilies').mockResolvedValue(['cpi'])
})
afterEach(() => { sessionStorage.clear(); vi.restoreAllMocks() })
async function render(element: React.ReactNode) {
  const host = document.createElement('div'), root = createRoot(host)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  await act(async () => root.render(<QueryClientProvider client={client}>{element}</QueryClientProvider>))
  return { host, root, client, close: async () => { await act(async () => root.unmount()); client.clear() } }
}
async function settle() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) }) }
it.each(['market', 'calendar-all', 'calendar-upcoming', 'calendar-history'] as const)('真实%s路由挂载独立选举日程并保留原列表入口', async scene => {
  pair()
  vi.spyOn(positioningEventsApi, 'read').mockResolvedValue(response)
  const view = await render(scene === 'market' ? <ProductPages scene={scene} onNavigate={vi.fn()} />
    : <DesignStatePage scene={scene} params={new URLSearchParams()} onNavigate={vi.fn()} />)
  try {
    await settle()
    const cards = view.host.querySelector('[aria-label="多事件事前卡片"]')
    expect(cards).not.toBeNull()
    expect(cards!.textContent).toContain('美国联邦选举')
    expect(cards!.querySelector('[data-independent-event-coverage]')?.textContent).toContain('outside:fixture')
    if (scene === 'market') {
      expect(view.host.querySelector('[aria-label="原事件预判"]')).not.toBeNull()
      expect(view.host.querySelector('[aria-label="重要日程类别"]')).toBeNull()
    }
    else { expect(view.host.querySelector('[aria-label="搜索宏观事件"]')).not.toBeNull(); expect(view.host.querySelector('[aria-label="原宏观账本类别"]')).not.toBeNull() }
    if (scene === 'calendar-upcoming') { expect(cards!.textContent).toContain('结束未知'); expect(cards!.textContent).not.toContain('美国各地当地日期') }
    if (scene === 'calendar-history') { expect(cards!.textContent).toContain('美国各地当地日期'); expect(cards!.querySelectorAll('article')).toHaveLength(1); expect(cards!.querySelector('article')?.textContent).not.toContain('结束未知') }
  } finally { await view.close() }
})
it('未配对不发事件GET，配对完成后自动读，owner切换不复用旧结果', async () => {
  const read = vi.spyOn(positioningEventsApi, 'read').mockResolvedValue(response)
  const view = await render(<PositioningEventCards />)
  try {
    await settle(); expect(read).not.toHaveBeenCalled()
    await act(async () => pair()); await settle()
    expect(read).toHaveBeenCalledTimes(1); expect(view.host.textContent).toContain('美国联邦选举')
    read.mockImplementation(() => new Promise<never>(() => undefined))
    await act(async () => pair('owner-B')); await settle()
    expect(read).toHaveBeenCalledTimes(2); expect(view.host.textContent).not.toContain('美国联邦选举')
  } finally { await view.close() }
})
it('同owner配对epoch更新后自动重读先前403，不需刷新或等轮询', async () => {
  pair()
  const read = vi.spyOn(positioningEventsApi, 'read').mockRejectedValueOnce(new Error('403')).mockResolvedValue(response)
  const view = await render(<PositioningEventCards />)
  try {
    await settle(); expect(view.host.textContent).toContain('事件材料暂时无法读取')
    await act(async () => pair()); await settle()
    expect(read).toHaveBeenCalledTimes(2); expect(view.host.textContent).toContain('美国联邦选举')
  } finally { await view.close() }
})
