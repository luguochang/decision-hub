// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ZodError } from 'zod'
import { api } from '../api/client'
import { MacroLiquidity, MacroLiquidityView } from './MacroLiquidity'
import { macroLiquidityApi, type MacroLiquiditySnapshot } from './macroLiquidityApi'
import { analysisRecordsApi } from './analysisRecordsApi'
import { ProductPages } from './ProductPages'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const sessionKey = 'decision-hub:settings-session.v1'
function pair(owner: string | null) {
  if (owner) sessionStorage.setItem(sessionKey, JSON.stringify({ owner_id: owner, csrf_token: 'private', expires_at: '2099-01-01T00:00:00Z' }))
  else sessionStorage.removeItem(sessionKey)
}
beforeEach(() => pair('owner'))
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); sessionStorage.clear() })
const metric = { id: 'net_liquidity', label: '净流动性', value: '5730.25', unit: 'billion_usd',
  observation_date: '2026-10-28', available_at: '2026-10-29T20:30:00Z', percentile_1y: '0.125', weekly_change: '-78.4', four_week_change: '21.2' }
const snapshot = (): MacroLiquiditySnapshot => ({ schema_version: 'macro-liquidity.v1', owner_id: 'owner',
  as_of: '2026-11-01T12:00:00Z', timing_basis: 'configured_release_schedule', vintage_status: 'current_visible_not_historical_vintage',
  gaps: {}, metrics: [metric] })
async function render(value: React.ReactNode, verify: (host: HTMLDivElement) => void | Promise<void>) {
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host)
  try { await act(async () => root.render(value)); await verify(host) }
  finally { await act(async () => root.unmount()); host.remove() }
}
async function withQuery(value: React.ReactNode, verify: (host: HTMLDivElement) => void | Promise<void>) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try { await render(<QueryClientProvider client={client}>{value}</QueryClientProvider>, verify) }
  finally { client.clear() }
}
async function settle() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 70)) }) }
function respond(value: unknown) { return new Response(JSON.stringify(value), { status: 200 }) }

it('显示当前值、可见时刻、一年分位及净流动性周和四周变化', async () => {
  await render(<MacroLiquidityView snapshot={snapshot()} />, host => {
    const row = host.querySelector('[data-metric="net_liquidity"]')!
    for (const text of ['净流动性', '5,730.25', '十亿美元', '12.5%', '-78.4', '+21.2', '2026/10/30', '04:30']) expect(row.textContent).toContain(text)
    expect(host.textContent).toContain('配置的发布时间')
    expect(host.textContent).toContain('历史版本')
  })
})
it('缺失的值、分位、变化和可见时间显示未知，不用零填充', async () => {
  const value = snapshot()
  value.metrics[0] = { ...metric, value: null, available_at: null, observation_date: null, percentile_1y: null, weekly_change: null, four_week_change: null }
  value.gaps = { net_liquidity: 'weekly_source_unavailable' }
  await render(<MacroLiquidityView snapshot={value} />, host => {
    const row = host.querySelector('[data-metric="net_liquidity"]')!
    expect(row.textContent?.match(/未知/g)?.length).toBeGreaterThanOrEqual(5)
    expect(row.textContent).not.toContain('0%')
    expect(host.textContent).toContain('weekly_source_unavailable')
  })
})
it('零值和零分位正常展示，不当成缺数据', async () => {
  const value = snapshot(); value.metrics[0] = { ...metric, value: '0', percentile_1y: '0', weekly_change: '0', four_week_change: '0' }
  await render(<MacroLiquidityView snapshot={value} />, host => {
    expect(host.querySelector('[data-metric="net_liquidity"]')?.textContent).toContain('0%')
    expect(host.querySelector('[data-metric="net_liquidity"]')?.textContent).not.toContain('未知')
  })
})
it('未配对时说明读取方式且不发送私有请求', async () => {
  pair(null)
  const fetch = vi.fn(() => Promise.reject(new Error('unexpected_private_read'))); vi.stubGlobal('fetch', fetch)
  await withQuery(<MacroLiquidity />, async host => {
    await settle(); expect(host.textContent).toContain('配对'); expect(fetch).not.toHaveBeenCalled()
  })
})
it('API错误可见且不冒充未知或零风险', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: 'macro_source_unavailable' }), { status: 409 })))
  await withQuery(<MacroLiquidity />, async host => {
    await settle(); expect(host.querySelector('[role="alert"]')?.textContent).toContain('macro_source_unavailable')
    expect(host.querySelector('[data-metric]')).toBeNull()
  })
})
it('owner切换后清除前一owner显示，读取新owner快照', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => respond(snapshot())))
  await withQuery(<MacroLiquidity />, async host => {
    await settle(); expect(host.textContent).toContain('5,730.25')
    vi.stubGlobal('fetch', vi.fn(async () => respond({ ...snapshot(), owner_id: 'second', metrics: [{ ...metric, value: '9000' }] })))
    await act(async () => { pair('second'); window.dispatchEvent(new Event('decision-hub-settings-session-changed')) })
    expect(host.textContent).not.toContain('5,730.25')
    await settle(); expect(host.textContent).toContain('9,000')
  })
})
it('会话失效事件立即隐藏已读取的私有快照', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => respond(snapshot())))
  await withQuery(<MacroLiquidity />, async host => {
    await settle(); expect(host.textContent).toContain('5,730.25')
    await act(async () => { pair(null); window.dispatchEvent(new Event('decision-hub-settings-session-unavailable')) })
    expect(host.textContent).not.toContain('5,730.25'); expect(host.textContent).toContain('配对')
  })
})
it('GET携带cookie和可选as_of，保留服务端原数值', async () => {
  const fetch = vi.fn(async () => respond(snapshot())); vi.stubGlobal('fetch', fetch)
  const result = await macroLiquidityApi.read('2026-11-01T12:00:00Z')
  expect(result.metrics[0].value).toBe('5730.25')
  const [url, options] = fetch.mock.calls[0] as unknown as [string, RequestInit]
  expect(url).toContain('/v1/decision-settings/research/macro-liquidity?as_of=2026-11-01T12%3A00%3A00Z')
  expect(options.credentials).toBe('include'); expect(options.method ?? 'GET').toBe('GET')
})
it('拒绝响应owner不匹配及请求中途切换owner', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => respond({ ...snapshot(), owner_id: 'other' })))
  await expect(macroLiquidityApi.read()).rejects.toThrow('macro_liquidity_owner_changed')
  vi.stubGlobal('fetch', vi.fn(async () => { pair('second'); return respond(snapshot()) }))
  await expect(macroLiquidityApi.read()).rejects.toThrow('macro_liquidity_owner_changed')
})
it.each(['NaN', 'Infinity', '1.01', '-0.01'])('拒绝非法或越界分位 %s', async percentile => {
  vi.stubGlobal('fetch', vi.fn(async () => respond({ ...snapshot(), metrics: [{ ...metric, percentile_1y: percentile }] })))
  await expect(macroLiquidityApi.read()).rejects.toThrow(ZodError)
})
it('研究页的流动性卡片位于全部分析记录之前', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => respond(snapshot())))
  vi.spyOn(api, 'operations').mockImplementation(() => new Promise<never>(() => undefined))
  vi.spyOn(api, 'researchRecentRuns').mockResolvedValue([])
  vi.spyOn(analysisRecordsApi, 'runs').mockResolvedValue([])
  await withQuery(<ProductPages scene="research" onNavigate={vi.fn()} />, async host => {
    await settle()
    const sections = Array.from(host.querySelectorAll('section[aria-label]')).map(section => section.getAttribute('aria-label'))
    expect(sections.indexOf('宏观流动性')).toBeGreaterThanOrEqual(0)
    expect(sections.indexOf('宏观流动性')).toBeLessThan(sections.indexOf('分析记录'))
  })
})
