// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ResearchRunView } from '../api/types'
import { api } from '../api/client'
import { settingsApi } from '../api/decisionSettings'
import { AnalysisRecords, AnalysisRecordsTable } from './AnalysisRecords'
import { analysisRecordsApi, type AnalysisRecord } from './analysisRecordsApi'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
afterEach(() => vi.restoreAllMocks())
let owner = 'owner'
beforeEach(() => { owner = 'owner'; vi.spyOn(settingsApi, 'session').mockImplementation(() => ({ owner_id: owner,
  csrf_token: 'private', expires_at: '2099-01-01T00:00:00Z' })) })
const probabilities = [{ outcome_id: 'up', value: '0.4' }, { outcome_id: 'neutral', value: '0.2' }, { outcome_id: 'down', value: '0.4' }] as const
const run = (status: ResearchRunView['status'], id: string = status) => ({ run_id: id, status,
  event_title: '原研究', created_at: '2026-10-29T00:23:00Z', artifact_id: status === 'failed' ? null : 'art',
  failure: status === 'failed' ? { error_code: 'provider_timeout', cause_code: null } : null,
  stop_reason: status === 'degraded' ? { code: 'mixed', detail: '审核材料受限' } : null,
} as ResearchRunView)
const detail = (id: string): AnalysisRecord => ({ owner_id: owner, run_id: id, instrument_id: 'okx:BTC-USDT-SWAP', horizon: '4h',
  admission_ref: { ref: 'original', hash: 'a'.repeat(64) }, baseline_probabilities: [...probabilities],
  final_probabilities: [...probabilities], action: { action: 'no_change', target_side: 'flat' },
  reason: '证据分歧，保留基准率', valid_until: '2026-10-29T01:00:00Z', gaps: [], error_code: null,
  report_error: null, score_error: null, score: null })
async function render(value: React.ReactNode, verify: (host: HTMLDivElement) => void | Promise<void>) {
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host)
  try { await act(async () => root.render(value)); await verify(host) }
  finally { await act(async () => root.unmount()); host.remove() }
}

it('显示完成行的三列概率、冻结操作理由、有效期和北京时间', async () => {
  await render(<AnalysisRecordsTable rows={[{ run: run('completed'), detail: detail('completed') }]} />, host => {
    expect(host.querySelectorAll('tbody tr')).toHaveLength(1)
    for (const label of ['基准率', '条件模型', '最终', '未接入', '研究完成', '维持空仓', '证据分歧', '09:00', '08:23']) expect(host.textContent).toContain(label)
    expect(host.querySelector('[data-probability="baseline"]')?.textContent).toContain('涨 40%')
    expect(host.querySelector('[data-probability="final"]')?.textContent).toContain('横 20%')
  })
})
it('降级研究保留一行并显示原因，不伪装完成', async () => {
  await render(<AnalysisRecordsTable rows={[{ run: run('degraded'), detail: { ...detail('degraded'), gaps: ['native_child_missing'] } }]} />, host => {
    expect(host.querySelectorAll('tbody tr')).toHaveLength(1)
    expect(host.textContent).toContain('降级'); expect(host.textContent).toContain('审核材料受限')
    expect(host.textContent).toContain('native_child_missing')
  })
})
it('列表材料口径为research_only时仍显示原Run的降级终态', async () => {
  await render(<AnalysisRecordsTable rows={[{ run: run('research_only'), detail: { ...detail('research_only'), run_status: 'degraded' } }]} />, host => {
    expect(host.textContent).toContain('降级')
    expect(host.textContent).toContain('仅供研究')
  })
})
it('失败研究显示错误码，未知最终概率不冒充基准率', async () => {
  await render(<AnalysisRecordsTable rows={[{ run: run('failed'), detail: { ...detail('failed'), final_probabilities: null, action: null, valid_until: null, reason: null } }]} />, host => {
    expect(host.textContent).toContain('研究失败'); expect(host.textContent).toContain('provider_timeout')
    expect(host.querySelector('[data-probability="final"]')?.textContent).toContain('未形成')
  })
})
it('无到期评分时显示待采集，不制造实际结果或零分', async () => {
  await render(<AnalysisRecordsTable rows={[{ run: run('completed'), detail: { ...detail('completed'), score: { status: 'pending', result: null } } }]} />, host => {
    expect(host.textContent).toContain('到期待采集'); expect(host.textContent).not.toContain('Brier 0')
  })
})
it('已评分行显示原实际方向、收益、Brier和log loss', async () => {
  await render(<AnalysisRecordsTable rows={[{ run: run('completed'), detail: { ...detail('completed'), score: {
    status: 'observed', result: { actual_category: 'down', actual_return_fraction: '-0.005', multiclass_brier: '0.56',
      log_loss: { status: 'finite', value: '0.916290731874', reason: null } } } } }]} />, host => {
    for (const label of ['实际下跌', '-0.5%', 'Brier 0.56', 'log loss 0.916290731874']) expect(host.textContent).toContain(label)
  })
})
it('读取失败仍显示该Run及错误，允许打开原记录', async () => {
  await render(<AnalysisRecordsTable rows={[{ run: run('failed'), error: 'original_unavailable' }]} />, host => {
    expect(host.textContent).toContain('original_unavailable')
    expect(host.querySelector('a')?.getAttribute('href')).toContain('run=failed')
  })
})
it('分页读取12次研究且不会被recent的8条上限截断', async () => {
  const first = Array.from({ length: 8 }, (_, i) => run('failed', `r${i}`)), last = Array.from({ length: 4 }, (_, i) => run('completed', `r${i + 8}`))
  vi.spyOn(api, 'researchRunsPage').mockResolvedValueOnce({ items: first, total: 12 }).mockResolvedValueOnce({ items: last, total: 12 })
  expect((await analysisRecordsApi.runs()).map(row => row.run_id)).toEqual(Array.from({ length: 12 }, (_, i) => `r${i}`))
  expect(api.researchRunsPage).toHaveBeenLastCalledWith({ limit: 100, offset: 8 })
})
it('研究页组件从列表渲染全部12行，摘要错误不隐藏失败行', async () => {
  const runs = Array.from({ length: 12 }, (_, i) => run(i < 10 ? 'failed' : 'completed', `r${i}`))
  vi.spyOn(analysisRecordsApi, 'runs').mockResolvedValue(runs)
  vi.spyOn(analysisRecordsApi, 'read').mockImplementation(async id => { if (id === 'r0') throw new Error('read_failed'); return detail(id) })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try { await render(<QueryClientProvider client={client}><AnalysisRecords /></QueryClientProvider>, async host => {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 80)) })
    expect(host.querySelectorAll('tbody tr')).toHaveLength(12)
    expect(host.textContent).toContain('共 12 次'); expect(host.textContent).toContain('read_failed')
  }) } finally { client.clear() }
})

it('显式刷新取得后来补齐的到期评分', async () => {
  vi.spyOn(analysisRecordsApi, 'runs').mockResolvedValue([run('completed')])
  vi.spyOn(analysisRecordsApi, 'read').mockResolvedValueOnce({ ...detail('completed'), score: { status: 'pending', result: null } })
    .mockResolvedValue({ ...detail('completed'), score: { status: 'observed', result: {
      actual_category: 'down', actual_return_fraction: '-0.005', multiclass_brier: '0.56' } } })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try { await render(<QueryClientProvider client={client}><AnalysisRecords /></QueryClientProvider>, async host => {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 80)) })
    const refresh = Array.from(host.querySelectorAll('button')).find(button => button.textContent === '刷新分析记录')
    expect(refresh).toBeDefined()
    await act(async () => refresh!.click())
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 80)) })
    expect(host.textContent).toContain('Brier 0.56')
  }) } finally { client.clear() }
})

it('owner切换后不能继续展示前一owner的缓存分析', async () => {
  vi.spyOn(analysisRecordsApi, 'runs').mockResolvedValue([run('completed')])
  vi.spyOn(analysisRecordsApi, 'read').mockResolvedValueOnce({ ...detail('completed'), reason: '前一owner私有理由' })
    .mockImplementation(async id => ({ ...detail(id), reason: '新owner分析' }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try { await render(<QueryClientProvider client={client}><AnalysisRecords /></QueryClientProvider>, async host => {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 80)) })
    expect(host.textContent).toContain('前一owner私有理由')
    await act(async () => { owner = 'second'; window.dispatchEvent(new Event('decision-hub-settings-session-changed')) })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 80)) })
    expect(host.textContent).not.toContain('前一owner私有理由')
    expect(host.textContent).toContain('新owner分析')
  }) } finally { client.clear() }
})

it('摘要响应的owner不匹配时拒绝读取', async () => {
  const original = globalThis.fetch
  globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ ...detail('r'), owner_id: 'different' }), { status: 200 }))
  try { await expect(analysisRecordsApi.read('r')).rejects.toThrow('perpetual_analysis_owner_changed') }
  finally { globalThis.fetch = original }
})
