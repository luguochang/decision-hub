// @vitest-environment jsdom
// Real calendar route controls and distinct source-family parameters.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi, type MockInstance } from 'vitest'
import { DesignStatePage } from './DesignStatePage'
import { api } from './api/client'
import { settingsApi } from './api/decisionSettings'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from './api/positioningEvents'
import type { MacroEventView } from './api/types'

vi.mock('./product/EventArchivePanel', () => ({ EventArchivePanel: () => null }))
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const at = '2026-11-05T00:00:00.001Z'
const independent = (family: string, title: string): PositioningEvent => ({ event_key: `independent:${family}`, family, title, phase: null,
  time_precision: 'date', scheduled_at: null, scheduled_date: '2026-11-17', source_timezone: 'America/New_York', jurisdiction: 'US',
  known_at: at, source_url: 'https://example.com/official-fixture', grade: null, requested_grade: 'A', card_state: 'calendar_only', due_at: null,
  consensus_value: null, consensus_status: 'expected_unknown', probabilities: null, scenarios: [],
  volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null,
  protective_guidance: 'fixture only; unknown direction', gaps: [] })
const important = [independent('us_federal_election', '美国联邦选举'), independent('mega_earnings', '科技巨头财报'), independent('boj', '独立BOJ日程')]
const response: PositioningEvents = { schema_version: 'positioning-events.v1', as_of: at, events: important, uncovered_families: [],
  catalog: important.map(row => ({ family: row.family, title: row.title, publisher: 'official fixture', frequency: 'scheduled', beijing_time: 'unknown',
    requested_grade: 'A' as const, measured_grade: null, measured_vol_ratio: null, average_btc_impact: null, sample_count: 0, source_url: row.source_url, coverage: {} })) }
const legacy = (index: number, family = 'cpi'): MacroEventView => ({ macro_event_id: `real-db-fixture-${index}`, family,
  scheduled_at: '2026-11-01T12:00:00Z', updated_at: at, source_id: 'official', source_authority: 'official', source_url: null,
  prior_value: null, consensus_value: null, actual_value: index, surprise: null, revision_flag: false, status: 'released' } as MacroEventView)
let page: MockInstance<typeof api.macroEventsPage>
let read: MockInstance<typeof positioningEventsApi.read>
beforeEach(() => {
  sessionStorage.clear()
  vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'owner-fixture', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' })
  vi.spyOn(api, 'macroEventFamilies').mockResolvedValue(['cpi', 'boj_mpm'])
  vi.spyOn(api, 'macroEvent').mockResolvedValue(legacy(1, 'boj_mpm'))
  page = vi.spyOn(api, 'macroEventsPage').mockImplementation(async request => ({ total: request.q === '选举' ? 0 : 120,
    items: request.q === '选举' ? [] : Array.from({ length: Math.min(50, 120 - request.offset) }, (_, i) => legacy(request.offset + i, request.family)) }))
  read = vi.spyOn(positioningEventsApi, 'read').mockResolvedValue(response)
})
afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear() })
async function settle() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 35)) }) }
async function render(initial = '') {
  const onNavigate = vi.fn()
  const host = document.createElement('div'), root = createRoot(host), client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  function Route() {
    const [route, setRoute] = useState({ scene: 'calendar-all' as Parameters<typeof DesignStatePage>[0]['scene'], query: initial })
    return <DesignStatePage scene={route.scene} params={new URLSearchParams(route.query)} onNavigate={(scene, params = {}) => {
      onNavigate(scene, params)
      const query = new URLSearchParams(); Object.entries(params).forEach(([key, value]) => { if (value) query.set(key, value) })
      setRoute({ scene: scene as typeof route.scene, query: query.toString() })
    }} />
  }
  await act(async () => root.render(<QueryClientProvider client={client}><Route /></QueryClientProvider>)); await settle()
  return { host, onNavigate, close: async () => { await act(async () => root.unmount()); client.clear() } }
}
async function choose(host: HTMLDivElement, label: string, value: string) {
  const select = host.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`)
  expect(select).not.toBeNull()
  await act(async () => { select!.value = value; select!.dispatchEvent(new Event('change', { bubbles: true })) }); await settle()
}
async function click(host: HTMLDivElement, label: string) {
  const button = [...host.querySelectorAll('button')].find(row => row.textContent?.trim() === label)
  expect(button).toBeDefined(); await act(async () => button!.click()); await settle()
}
it('共享搜索、scope和两种类别均在首卡之前，独立选项来自同次catalog', async () => {
  const view = await render()
  try {
    const first = view.host.querySelector('article')!
    expect(first).not.toBeNull()
    for (const selector of ['[aria-label="搜索宏观事件"]', '[aria-label="原宏观账本类别"]', '[aria-label="重要日程类别"]', '.design-tab-row']) {
      const control = view.host.querySelector(selector); expect(control).not.toBeNull()
      expect(control!.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    }
    const options = [...view.host.querySelectorAll<HTMLSelectElement>('select[aria-label="重要日程类别"] option')].map(option => option.value)
    expect(options).toEqual(['all', 'us_federal_election', 'mega_earnings', 'boj'])
    expect(read).toHaveBeenCalledTimes(1)
  } finally { await view.close() }
})
it('boj和boj_mpm严格隔离；两种筛选各改各区，未额外读取重要API', async () => {
  const view = await render()
  try {
    await choose(view.host, '重要日程类别', 'boj')
    expect(view.host.querySelectorAll('article')).toHaveLength(1)
    expect(view.host.querySelector('article')?.textContent).toContain('独立BOJ日程')
    expect(page.mock.calls.at(-1)![0].family).toBeUndefined()
    await choose(view.host, '原宏观账本类别', 'boj_mpm')
    expect(page.mock.calls.at(-1)![0].family).toBe('boj_mpm')
    expect(view.host.querySelector<HTMLSelectElement>('[aria-label="重要日程类别"]')?.value).toBe('boj')
    expect(view.host.querySelector('article')?.textContent).toContain('独立BOJ日程')
    expect(page.mock.calls.every(([args]) => !('important_family' in args))).toBe(true)
    expect(read).toHaveBeenCalledTimes(1)
  } finally { await view.close() }
})
it('独立联邦选举可选择，搜索共享，清除后原50行和顺序恢复', async () => {
  const view = await render()
  try {
    const original = [...view.host.querySelectorAll('.design-event-row')].map(row => row.textContent)
    expect(original).toHaveLength(50)
    await choose(view.host, '重要日程类别', 'us_federal_election')
    const input = view.host.querySelector<HTMLInputElement>('[aria-label="搜索宏观事件"]')!
    await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '选举'); input.dispatchEvent(new Event('input', { bubbles: true })) }); await settle()
    expect(view.host.querySelector('article')?.textContent).toContain('美国联邦选举')
    expect(view.host.querySelectorAll('.design-event-row')).toHaveLength(0)
    expect(page.mock.calls.at(-1)![0].q).toBe('选举')
    await click(view.host, '清除筛选')
    expect([...view.host.querySelectorAll('.design-event-row')].map(row => row.textContent)).toEqual(original)
    expect(view.host.querySelector<HTMLSelectElement>('[aria-label="重要日程类别"]')?.value).toBe('all')
    expect(view.host.querySelector<HTMLSelectElement>('[aria-label="原宏观账本类别"]')?.value).toBe('all')
  } finally { await view.close() }
})
it('scope、分页、原事件详情及返回URL保持两类别和q/back，不造独立DB ID', async () => {
  const view = await render(new URLSearchParams({ q: 'policy', family: 'boj_mpm', important_family: 'boj', offset: '50', back: '#/market' }).toString())
  try {
    await click(view.host, '下一页')
    expect(view.onNavigate.mock.calls.at(-1)).toEqual(['calendar-all', expect.objectContaining({ q: 'policy', family: 'boj_mpm', important_family: 'boj', offset: '100', back: '#/market' })])
    await click(view.host, '历史发布')
    expect(view.onNavigate.mock.calls.at(-1)).toEqual(['calendar-history', expect.objectContaining({ q: 'policy', family: 'boj_mpm', important_family: 'boj', back: '#/market' })])
    await act(async () => (view.host.querySelector('.design-event-row') as HTMLButtonElement).click()); await settle()
    const [scene, args] = view.onNavigate.mock.calls.at(-1)!
    expect(scene).toBe('event'); expect(args.event).toMatch(/^real-db-fixture-/)
    expect(args.important_family).toBe('boj'); expect(args.family).toBe('boj_mpm')
    const back = new URLSearchParams(args.back.split('?')[1])
    expect(back.get('important_family')).toBe('boj'); expect(back.get('family')).toBe('boj_mpm'); expect(back.get('q')).toBe('policy'); expect(back.get('back')).toBe('#/market')
    const push = vi.spyOn(window.history, 'pushState').mockImplementation(() => {})
    await act(async () => view.host.querySelector<HTMLButtonElement>('[aria-label="关闭事件详情"]')!.click())
    expect(push).toHaveBeenCalledWith(null, '', args.back)
  } finally { await view.close() }
})
it('无配对身份时重要类别禁用且不触发重要API', async () => {
  vi.mocked(settingsApi.session).mockReturnValue(null)
  const view = await render()
  try { expect(view.host.querySelector<HTMLSelectElement>('[aria-label="重要日程类别"]')?.disabled).toBe(true); expect(read).not.toHaveBeenCalled() }
  finally { await view.close() }
})
it('改变重要类别保留原页码，不重取原列表；原类别和共享搜索仍复位旧页码', async () => {
  const view = await render(new URLSearchParams({ family: 'boj_mpm', important_family: 'boj', offset: '50', back: '#/market' }).toString())
  try {
    await choose(view.host, '重要日程类别', 'us_federal_election')
    expect(view.onNavigate.mock.calls.at(-1)).toEqual(['calendar-all', expect.objectContaining({ family: 'boj_mpm', important_family: 'us_federal_election', offset: '50', back: '#/market' })])
    expect(page).toHaveBeenCalledTimes(1)
    await choose(view.host, '原宏观账本类别', 'cpi')
    expect(view.onNavigate.mock.calls.at(-1)![1].offset).toBeUndefined()
    expect(view.onNavigate.mock.calls.at(-1)![1].important_family).toBe('us_federal_election')
    expect(page.mock.calls.at(-1)![0]).toEqual({ limit: 50, offset: 0, scope: 'all', family: 'cpi', q: undefined })
    await click(view.host, '即将发生')
    await click(view.host, '清除筛选')
    expect(view.onNavigate.mock.calls.at(-1)).toEqual(['calendar-upcoming', { back: '#/market' }])
    expect(view.host.querySelectorAll('.design-event-row')).toHaveLength(50)
    expect(read).toHaveBeenCalledTimes(1)
  } finally { await view.close() }
})
it('未知重要类别深链保持待核状态，不能把原boj_mpm冒充独立boj', async () => {
  const view = await render('family=boj_mpm&important_family=boj_mpm')
  try {
    const select = view.host.querySelector<HTMLSelectElement>('[aria-label="重要日程类别"]')!
    expect(select.value).toBe('boj_mpm')
    expect(select.selectedOptions[0].textContent).toContain('目录待核对')
    expect(select.selectedOptions[0].disabled).toBe(true)
    expect(view.host.querySelectorAll('article')).toHaveLength(0)
    expect(page.mock.calls.at(-1)![0].family).toBe('boj_mpm')
    await choose(view.host, '重要日程类别', 'boj')
    expect(view.host.querySelector('article')?.textContent).toContain('独立BOJ日程')
  } finally { await view.close() }
})
it.each(['error', 'empty'] as const)('目录%s时禁用独立类别，如实保留未知选择且不重试', async state => {
  if (state === 'error') read.mockRejectedValue(new Error('fixture_offline'))
  else read.mockResolvedValue({ ...response, catalog: [], events: [] })
  const view = await render('important_family=boj')
  try {
    const select = view.host.querySelector<HTMLSelectElement>('[aria-label="重要日程类别"]')!
    expect(select.disabled).toBe(true)
    expect(select.value).toBe('boj')
    expect(select.selectedOptions[0].textContent).toContain('目录待核对')
    expect(view.host.textContent).toContain(state === 'error' ? '重要日程目录读取失败' : '重要日程目录暂无可核对类别')
    expect(read).toHaveBeenCalledTimes(1)
  } finally { await view.close() }
})
