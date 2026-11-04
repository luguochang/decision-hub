// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, type PositioningEvents } from '../api/positioningEvents'
import { eventFull } from '../api/positioningEventFull.fixture'
import { PositioningEventCards } from './PositioningEventCards'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
afterEach(() => vi.restoreAllMocks())
beforeEach(() => vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'fixture-owner', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
it('the actual event card consumes full unknown crowding and explains the real source gap', async () => {
  vi.spyOn(positioningEventsApi, 'read').mockResolvedValue(eventFull() as unknown as PositioningEvents)
  const host = document.createElement('div'), root = createRoot(host)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) })
    const context = host.querySelector('[data-event-market-context]')!
    expect(context.textContent).toContain('双源实时持仓背景')
    expect(context.textContent).toContain('状态未知')
    expect(context.textContent).toContain('OKX 90天资金费参考不足')
    expect(context.textContent).not.toContain('90%')
    expect(host.textContent).toContain('方向保持未知')
  } finally { await act(async () => root.unmount()); client.clear() }
})
