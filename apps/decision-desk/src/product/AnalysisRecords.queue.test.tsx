// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ResearchRunView } from '../api/types'
import { settingsApi } from '../api/decisionSettings'
import { AnalysisRecordsTable, useAnalysisRecords, type AnalysisRecordsState } from './AnalysisRecords'
import { analysisRecordsApi } from './analysisRecordsApi'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const run = (id: string, minute: number, artifact = true) => ({ run_id: id,
  created_at: `2026-11-05T00:${String(minute).padStart(2, '0')}:00Z`, updated_at: '2026-11-05T01:00:00Z',
  status: artifact ? 'completed' : 'failed', artifact_id: artifact ? `artifact-${id}` : null,
  admission_origin: 'manual', event_title: 'controlled queue fixture' }) as ResearchRunView
const reports = () => [run('old', 1), run('newest', 3), run('middle', 2)]
const detail = (id: string, owner: string) => ({ owner_id: owner, run_id: id,
  instrument_id: 'okx:BTC-USDT-SWAP', horizon: '4h', admission_ref: null,
  baseline_probabilities: null, final_probabilities: null, action: null,
  reason: `loaded-${owner}-${id}`, valid_until: null, gaps: [], error_code: null,
  report_error: null, score_error: null, score: null })
type Pending = { id: string; owner: string; signal: AbortSignal; done: boolean; finish: () => void }
type Mounted = { root: Root; client: QueryClient; host: HTMLDivElement; state: AnalysisRecordsState; closed: boolean }
let owner: string, list: ResearchRunView[], requests: Pending[], mounted: Mounted[]

beforeEach(() => {
  owner = 'owner-A'; list = reports(); requests = []; mounted = []
  vi.spyOn(settingsApi, 'session').mockImplementation(() => ({ owner_id: owner,
    csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
  vi.spyOn(analysisRecordsApi, 'runs').mockImplementation(async () => list)
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const match = /^\/v1\/decision-settings\/research\/analysis\/([^/]+)$/.exec(String(input).split('?')[0])
    if (!match) return Promise.reject(new Error('fixture denies all other transport'))
    if (String(input).endsWith('?read_scope=metadata_only') && list.some(row => row.run_id === decodeURIComponent(match[1]) && row.artifact_id)) {
      return Promise.resolve(new Response(JSON.stringify({ ...detail(decodeURIComponent(match[1]), owner), read_scope: 'metadata_only', reason: null }), { status: 200 }))
    }
    return new Promise<Response>((resolve, reject) => {
      const captured = owner, signal = init!.signal as AbortSignal
      const entry: Pending = { id: decodeURIComponent(match[1]), owner: captured, signal,
        done: false, finish: () => { entry.done = true; resolve(new Response(
          JSON.stringify(detail(entry.id, captured)), { status: 200 })) } }
      requests.push(entry)
      if (signal.aborted) reject(signal.reason)
      else signal.addEventListener('abort', () => reject(signal.reason), { once: true })
    })
  }))
})
afterEach(async () => {
  for (const page of mounted) await close(page)
  vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals()
})
async function flush() {
  await act(async () => {
    if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(1)
    else await new Promise(resolve => setTimeout(resolve, 25))
  })
}
async function close(page: Mounted) {
  if (!page.closed) { await act(async () => page.root.unmount()); page.closed = true }
  page.client.clear(); page.host.remove()
}
async function mount() {
  const host = document.createElement('div'); document.body.append(host)
  const page = { host, root: createRoot(host), client: new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } } }), closed: false } as Mounted
  page.client.setQueryData(['analysis-records'], list)
  function Harness() { page.state = useAnalysisRecords(); return <AnalysisRecordsTable rows={page.state.rows} /> }
  mounted.push(page)
  await act(async () => page.root.render(<QueryClientProvider client={page.client}><Harness /></QueryClientProvider>))
  await flush()
  return page
}
const active = () => requests.filter(row => !row.done && !row.signal.aborted)
async function finish(entry: Pending) { await act(async () => entry.finish()); await flush() }

it('保留27行，完整报告只有一个且newest优先，metadata独立四路不受慢报告阻塞', async () => {
  list = [...reports(), ...Array.from({ length: 24 }, (_, i) => run(`meta-${i}`, i + 4, false))]
  const page = await mount()
  expect(page.host.querySelectorAll('[data-run-id]')).toHaveLength(27)
  const fullIds = new Set(['old', 'newest', 'middle'])
  expect(active().filter(row => fullIds.has(row.id)).map(row => row.id)).toEqual(['newest'])
  expect(active().filter(row => !fullIds.has(row.id))).toHaveLength(4)
  const metadata = active().find(row => !fullIds.has(row.id))!
  await finish(metadata)
  expect(page.host.textContent).toContain(`loaded-owner-A-${metadata.id}`)
  expect(active().filter(row => !fullIds.has(row.id))).toHaveLength(4)
  expect(requests.filter(row => fullIds.has(row.id))).toHaveLength(1)
  await finish(active().find(row => row.id === 'newest')!)
  expect(active().filter(row => fullIds.has(row.id)).map(row => row.id)).toEqual(['middle'])
  expect(page.host.querySelectorAll('[data-run-id]')).toHaveLength(27)
})

it('两个独立页面消费者仍共用一个完整报告通道，不共享读取结果', async () => {
  const first = await mount(), second = await mount()
  expect(active()).toHaveLength(1)
  expect(requests[0].id).toBe('newest')
  await finish(requests[0])
  expect(first.host.textContent).toContain('loaded-owner-A-newest')
  expect(second.host.textContent).not.toContain('loaded-owner-A-newest')
  expect(active()).toHaveLength(1)
  expect(active()[0].id).toBe('newest')
})

it('owner变化取消旧排队和活动请求，旧结果不露出，新的队列仍从newest开始', async () => {
  const page = await mount()
  expect(requests).toHaveLength(1)
  const old = requests[0]
  owner = 'owner-B'
  await act(async () => window.dispatchEvent(new Event('decision-hub-settings-session-changed')))
  await flush()
  expect(old.signal.aborted).toBe(true)
  expect(requests.filter(row => row.owner === 'owner-A')).toHaveLength(1)
  expect(active().map(row => [row.owner, row.id])).toEqual([['owner-B', 'newest']])
  await finish(old)
  expect(page.host.textContent).not.toContain('loaded-owner-A')
  await finish(active()[0])
  expect(page.host.textContent).toContain('loaded-owner-B-newest')
})

it('卸载取消未发送的旧队列，重入不发送旧middle和old', async () => {
  const first = await mount()
  expect(requests).toHaveLength(1)
  await close(first); await flush()
  expect(requests[0].signal.aborted).toBe(true)
  expect(requests).toHaveLength(1)
  await mount()
  expect(requests.map(row => row.id)).toEqual(['newest', 'newest'])
})

it('refresh取消上一轮待发队列且重新读取，不在旧活动请求后继续发送旧队列', async () => {
  const page = await mount()
  expect(requests).toHaveLength(1)
  await act(async () => page.state.refresh()); await flush()
  expect(requests[0].signal.aborted).toBe(true)
  expect(requests.map(row => row.id)).toEqual(['newest', 'newest'])
  await finish(active()[0])
  expect(active().map(row => row.id)).toEqual(['middle'])
  expect(requests.filter(row => row.id === 'middle')).toHaveLength(1)
})

it('120秒内不提前失败，达到单次期限后行错误可见，列表心跳不自动重试', async () => {
  vi.useFakeTimers()
  list = [run('slow', 1)]
  const page = await mount()
  expect(requests).toHaveLength(1)
  await act(async () => vi.advanceTimersByTimeAsync(119_000))
  expect(requests[0].signal.aborted).toBe(false)
  await act(async () => vi.advanceTimersByTimeAsync(1_001)); await flush()
  expect(requests[0].signal.aborted).toBe(true)
  expect(page.host.textContent).toContain('读取失败')
  expect(page.host.textContent).toContain('请求超时')
  await act(async () => vi.advanceTimersByTimeAsync(120_000)); await flush()
  expect(requests).toHaveLength(1)
})
