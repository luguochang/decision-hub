// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ResearchRunView } from '../api/types'
import { saveSettingsSelection, settingsApi } from '../api/decisionSettings'
import { AnalysisRecordsTable, useAnalysisRecords, type AnalysisRecordsState } from './AnalysisRecords'
import { analysisRecordsApi } from './analysisRecordsApi'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const selected = { account_kind: 'user_declared' as const, account_id: 'current', instrument_id: 'okx:BTC-USDT-SWAP' as const, profile_ref: 'profile' }
const prior = [{ outcome_id: 'up', value: '.6' }, { outcome_id: 'neutral', value: '.3' }, { outcome_id: 'down', value: '.1' }]
const run = (id: string, minute: number, artifact = true) => ({ run_id: id, status: artifact ? 'completed' : 'failed',
  created_at: `2026-11-05T00:${String(minute).padStart(2, '0')}:00Z`, updated_at: '2026-11-05T01:00:00Z',
  artifact_id: artifact ? `art-${id}` : null, event_title: 'title intentionally carries no scope', admission_origin: 'manual' }) as ResearchRunView
const partition = (id: string) => id === 'other-newest' ? { ...selected, account_id: 'other' }
  : id === 'eth-newer' ? { ...selected, instrument_id: 'okx:ETH-USDT-SWAP' } : selected
const body = (id: string, owner: string, metadata: boolean) => ({ owner_id: owner, run_id: id,
  read_scope: metadata ? 'metadata_only' : 'full', instrument_id: partition(id).instrument_id, horizon: '4h', partition: partition(id),
  admission_ref: null, baseline_probabilities: prior, final_probabilities: null, action: null,
  reason: metadata ? null : `verified-${owner}-${id}`, valid_until: null, gaps: [], error_code: null, report_error: null, score_error: null, score: null })
type Request = { id: string; owner: string; metadata: boolean; signal: AbortSignal; done: boolean; finish: () => void }
let owner: string, list: ResearchRunView[], requests: Request[], deferMetadata: boolean
let mounted: { root: Root; host: HTMLDivElement; client: QueryClient; state: AnalysisRecordsState } | undefined
beforeEach(() => {
  owner = 'owner-A'; list = [run('current-old', 1), run('other-newest', 3), run('eth-newer', 2)]; requests = []; deferMetadata = true
  saveSettingsSelection(owner, selected)
  vi.spyOn(settingsApi, 'session').mockImplementation(() => ({ owner_id: owner, csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
  vi.spyOn(analysisRecordsApi, 'runs').mockImplementation(async () => list)
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://fixture.invalid'), id = decodeURIComponent(url.pathname.split('/').at(-1)!)
    const metadata = url.searchParams.get('read_scope') === 'metadata_only'
    return new Promise<Response>((resolve, reject) => {
      const entry: Request = { id, owner, metadata, signal: init!.signal as AbortSignal, done: false,
        finish: () => { entry.done = true; resolve(new Response(JSON.stringify(body(id, entry.owner, metadata)), { status: 200 })) } }
      requests.push(entry)
      entry.signal.addEventListener('abort', () => reject(entry.signal.reason), { once: true })
      if (metadata && !deferMetadata) entry.finish()
    })
  }))
})
afterEach(async () => {
  if (mounted) { await act(async () => mounted!.root.unmount()); mounted.client.clear(); mounted.host.remove(); mounted = undefined }
  vi.restoreAllMocks(); vi.unstubAllGlobals(); sessionStorage.clear()
})
const flush = async () => { await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) }) }
async function mount() {
  const host = document.createElement('div'); document.body.append(host)
  mounted = { root: createRoot(host), host, client: new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } }), state: undefined! }
  mounted.client.setQueryData(['analysis-records'], list)
  function Harness() { mounted!.state = useAnalysisRecords(); return <AnalysisRecordsTable rows={mounted!.state.rows} /> }
  await act(async () => mounted!.root.render(<QueryClientProvider client={mounted!.client}><Harness /></QueryClientProvider>))
  await flush(); return mounted
}
const active = (metadata: boolean) => requests.filter(r => r.metadata === metadata && !r.done && !r.signal.aborted)
async function finish(entry: Request) { await act(async () => entry.finish()); await flush() }

it('先核全部artifact真实范围后，当前保存partition的旧报告优先于其他账户和ETH新报告', async () => {
  list.push(...Array.from({ length: 6 }, (_, i) => run(`failed-${i}`, i + 4, false)))
  const page = await mount()
  expect(page.host.querySelectorAll('[data-run-id]')).toHaveLength(9)
  expect(active(true)).toHaveLength(4)
  expect(active(false)).toHaveLength(0)
  for (const id of ['other-newest', 'eth-newer']) await finish(active(true).find(r => r.id === id)!)
  expect(active(false)).toHaveLength(0)
  await finish(active(true).find(r => r.id === 'current-old')!)
  expect(active(false).map(r => r.id)).toEqual(['current-old'])
  expect(active(true)).toHaveLength(4)
  expect(page.host.textContent).toContain('报告原件仍待核验')
  const metadata = active(true)[0]
  await finish(metadata)
  expect(page.state.rows.find(r => r.run.run_id === metadata.id)?.detail?.instrument_id).toBe(selected.instrument_id)
  expect(active(false).map(r => r.id)).toEqual(['current-old'])
  await finish(active(false)[0])
  expect(page.host.textContent).toContain('verified-owner-A-current-old')
  expect(active(false).map(r => r.id)).toEqual(['other-newest'])
  expect(page.host.querySelectorAll('[data-run-id]')).toHaveLength(9)
})

it('metadata owner切换取消旧四路及未发full，旧scope结果不能启动或显示旧owner内容', async () => {
  const page = await mount(), previous = [...requests]
  owner = 'owner-B'; saveSettingsSelection(owner, selected)
  await act(async () => window.dispatchEvent(new Event('decision-hub-settings-session-changed'))); await flush()
  expect(previous.every(r => r.signal.aborted)).toBe(true)
  for (const request of previous) await finish(request)
  expect(requests.filter(r => r.owner === 'owner-A' && !r.metadata)).toHaveLength(0)
  for (const request of [...active(true)]) await finish(request)
  expect(active(false).map(r => [r.owner, r.id])).toEqual([['owner-B', 'current-old']])
  expect(page.host.textContent).not.toContain('verified-owner-A')
})

it('无artifact失败行保留准入冻结基准率，不发完整报告或冒最终概率', async () => {
  list = [run('failed-with-prior', 1, false)]; deferMetadata = false
  const page = await mount()
  expect(requests).toHaveLength(1)
  expect(requests[0].metadata).toBe(true)
  expect(page.host.querySelector('[data-probability="baseline"]')?.textContent).toContain('涨 60%')
  expect(page.host.querySelector('[data-probability="baseline"]')?.textContent).toContain('准入资料')
  expect(page.host.querySelector('[data-probability="final"]')?.textContent).not.toContain('60%')
})

it('metadata失败但原完整认证成功后不保留过时的范围读取错误', async () => {
  list = [run('current-old', 1)]
  vi.stubGlobal('fetch', vi.fn(async input => String(input).endsWith('?read_scope=metadata_only')
    ? new Response(JSON.stringify({ detail: 'fixture_metadata_failed' }), { status: 500 })
    : new Response(JSON.stringify(body('current-old', owner, false)), { status: 200 })))
  const page = await mount(); await flush()
  expect(page.state.rows[0].detail?.reason).toBe('verified-owner-A-current-old')
  expect(page.state.rows[0].error).toBeUndefined()
  expect(vi.mocked(fetch).mock.calls).toHaveLength(2)
})

it('显式metadata响应不得夹带最终概率或建议，默认full不能接受metadata冒认证', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ...body('current-old', owner, true),
    final_probabilities: [{ outcome_id: 'up', value: '.4' }, { outcome_id: 'neutral', value: '.2' }, { outcome_id: 'down', value: '.4' }] }), { status: 200 })))
  await expect(analysisRecordsApi.read('current-old', undefined, undefined, 'metadata_only')).rejects.toThrow()
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body('current-old', owner, true)), { status: 200 })))
  await expect(analysisRecordsApi.read('current-old')).rejects.toThrow('perpetual_analysis_full_scope_required')
})


it('metadata-only接受固定额度拒绝元数据并保持最终字段为空', async () => {
  const raw = { ...body('quota', owner, true), error_code: 'dsh_turn_error',
    failure_cause: { code: 'provider_credits_rejected', known_at: '2026-11-01T00:00:00Z',
      source_ref: { output_id: 'model_finish_' + 'a'.repeat(40), payload_hash: 'b'.repeat(64) } } }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(raw), { status: 200 })))
  const row = await analysisRecordsApi.read('quota', undefined, undefined, 'metadata_only')
  expect(row.failure_cause).toEqual(raw.failure_cause)
  expect(row.reason).toBeNull(); expect(row.final_probabilities).toBeNull()
})

it.each(['raw_message', 'unknown_code', 'final_reason', 'other_owner'])('额度元数据拒绝非法边界：%s', async damage => {
  const raw = { ...body('quota', owner, true), failure_cause: {
    code: 'provider_credits_rejected', known_at: '2026-11-01T00:00:00Z',
    source_ref: { output_id: 'model_finish_' + 'a'.repeat(40), payload_hash: 'b'.repeat(64) } } }
  if (damage === 'raw_message') Object.assign(raw.failure_cause, { message: 'private' })
  if (damage === 'unknown_code') raw.failure_cause.code = 'anything'
  if (damage === 'final_reason') raw.reason = 'prediction'
  if (damage === 'other_owner') raw.owner_id = 'other-owner'
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(raw), { status: 200 })))
  await expect(analysisRecordsApi.read('quota', undefined, undefined, 'metadata_only')).rejects.toThrow()
})

it('metadata-only接受认证连接失败，保持原失败码和最终字段为空', async () => {
  const raw = { ...body('transport', owner, true), error_code: 'dsh_turn_error',
    failure_cause: { code: 'provider_transport_failed', known_at: '2026-11-01T00:00:00Z',
      source_ref: { output_id: 'model_finish_' + 'a'.repeat(40), payload_hash: 'b'.repeat(64) } } }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(raw), { status: 200 })))
  const row = await analysisRecordsApi.read('transport', undefined, undefined, 'metadata_only')
  expect(row.failure_cause).toEqual(raw.failure_cause)
  expect(row.error_code).toBe('dsh_turn_error')
  expect([row.reason, row.final_probabilities, row.action, row.score]).toEqual([null, null, null, null])
})

it.each(['raw_message', 'unknown_code', 'bad_ref', 'other_owner'])('连接元数据保持严格边界：%s', async damage => {
  const raw = { ...body('transport', owner, true), failure_cause: {
    code: 'provider_transport_failed', known_at: '2026-11-01T00:00:00Z',
    source_ref: { output_id: 'model_finish_' + 'a'.repeat(40), payload_hash: 'b'.repeat(64) } } }
  if (damage === 'raw_message') Object.assign(raw.failure_cause, { message: 'private' })
  if (damage === 'unknown_code') raw.failure_cause.code = 'TRANSPORT'
  if (damage === 'bad_ref') raw.failure_cause.source_ref.payload_hash = 'invalid'
  if (damage === 'other_owner') raw.owner_id = 'other-owner'
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(raw), { status: 200 })))
  await expect(analysisRecordsApi.read('transport', undefined, undefined, 'metadata_only')).rejects.toThrow()
})
