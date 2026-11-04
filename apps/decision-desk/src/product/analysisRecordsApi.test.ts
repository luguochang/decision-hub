// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { analysisRecordsApi } from './analysisRecordsApi'

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })
const legacy = { owner_id: 'owner', run_id: 'run', instrument_id: 'okx:BTC-USDT-SWAP', horizon: '4h', admission_ref: null,
  baseline_probabilities: null, final_probabilities: null, action: null, reason: null, valid_until: null,
  gaps: [], error_code: null, report_error: null, score_error: null, score: null }
function transport(raw: unknown) {
  vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'owner', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(raw), { status: 200 })))
}
it('旧分析响应没有新时点或分区仍可读取，不生成默认发表或预测窗口', async () => {
  transport(legacy)
  const row = await analysisRecordsApi.read('run')
  expect(row.published_at).toBeUndefined()
  expect(row.forecast_window_end).toBeUndefined()
  expect(row.partition).toBeUndefined()
})
it('新分析时点与分区按原只读响应保留，包括窗口与建议有效期的差别', async () => {
  const clocks = { published_at: '2026-11-01T00:30:00Z', forecast_as_of: '2026-11-01T00:00:00Z',
    forecast_window_start: '2026-11-01T00:30:00Z', forecast_window_end: '2026-11-01T04:30:00Z',
    valid_until: '2026-11-01T04:00:00Z', publication_status: 'available',
    partition: { account_kind: 'user_declared', account_id: 'declared', instrument_id: 'okx:BTC-USDT-SWAP', profile_ref: 'profile' } }
  transport({ ...legacy, ...clocks })
  const row = await analysisRecordsApi.read('run')
  expect(row).toMatchObject(clocks)
  expect(vi.mocked(fetch).mock.calls.every(([, init]) => (init?.method ?? 'GET') === 'GET')).toBe(true)
})
it('增加摘要字段后仍拒绝其他owner的分析原件', async () => {
  transport({ ...legacy, owner_id: 'other' })
  await expect(analysisRecordsApi.read('run')).rejects.toThrow('perpetual_analysis_owner_changed')
})
