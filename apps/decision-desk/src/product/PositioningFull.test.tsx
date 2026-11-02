// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningOverviewApi, type PositioningOverview } from '../api/positioningOverview'
import { overview, proxy } from '../api/positioningFull.fixture'
import { PositioningSummary } from './PositioningSummary'
import { ResearchSignalBoard } from './ResearchSignalBoard'
import { PerpetualForecastBasisPanel } from './PerpetualForecastBasisPanel'
import { positioningSchema, type PerpetualForecastBasis } from '../api/perpetualForecastBasis'
import { analysisRecordsApi } from './analysisRecordsApi'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })
async function render(node: React.ReactNode, verify: (host: HTMLDivElement) => void) {
  const host = document.createElement('div'), root = createRoot(host)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>{node}</QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 90)) })
    verify(host)
  } finally { await act(async () => root.unmount()); client.clear() }
}
it('legacy C is labeled research proxy without liquidation confirmation', async () => {
  await render(<PositioningSummary value={proxy()} />, host => {
    expect(host.textContent).toContain('历史单源研究代理')
    expect(host.textContent).toContain('未含清算确认')
  })
})
it('the real four-region page consumes v2 full unknown and keeps model numbers in proxy section', async () => {
  vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'owner', csrf_token: 'read', expires_at: '2099-01-01T00:00:00Z' })
  vi.spyOn(analysisRecordsApi, 'runs').mockResolvedValue([])
  vi.spyOn(positioningOverviewApi, 'read').mockResolvedValue(overview() as unknown as PositioningOverview)
  vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 503 })))
  await render(<ResearchSignalBoard />, host => {
    expect(host.querySelectorAll('nav[aria-label="研究固定区域"] button')).toHaveLength(4)
    const market = host.querySelector('#signal-market')!
    expect(market.querySelector('[data-full-positioning]')).not.toBeNull()
    expect(market.textContent).toContain('双源实时风险观测')
    expect(market.textContent).toContain('OKX 90天资金费参考不足')
    expect(market.textContent).toContain('清算确认未知')
    expect(market.textContent).toContain('历史单源研究代理')
    expect(market.textContent).toContain('已确认单边清算超过历史阈值')
  })
})
it('the frozen research basis panel consumes its own full observation beside the proxy summary', async () => {
  const monitored = overview().instruments[0]
  const basis = { horizon: '4h', baseline_probabilities: [], model_probabilities: null, relation: 'unknown',
    research_materials_ref: { ref: 'frozen' }, research_materials: { direction_base_rate: { as_of: monitored.as_of,
      window_90d: { window_start: '2026-01-01T00:00:00Z', window_end: monitored.as_of } } },
    positioning: positioningSchema.parse({ ...proxy(), feature_semantics: 'binance-research-proxy.v1',
      live_observation: monitored.live_observation }) } as unknown as PerpetualForecastBasis
  await render(<PerpetualForecastBasisPanel basis={basis} />, host => {
    expect(host.querySelector('[data-full-positioning]')).not.toBeNull()
    expect(host.querySelector('[data-full-positioning]')?.textContent).toContain('研究冻结的双源风险观测')
    expect(host.textContent).toContain('历史单源研究代理')
  })
})
