// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { settingsApi } from './decisionSettings'
import { positioningOverviewApi, positioningOverviewSchema } from './positioningOverview'
import { overview } from './positioningFull.fixture'

let owner = 'owner'
beforeEach(() => { owner = 'owner'; vi.spyOn(settingsApi, 'session').mockImplementation(() => ({ owner_id: owner, csrf_token: 'private', expires_at: '2099-01-01T00:00:00Z' })) })
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })
const sample = () => ({ schema_version: 'positioning-overview.v1', owner_id: 'owner', as_of: '2026-11-01T00:00:00Z',
  model: { status: 'not_qualified', model_version: 'm1', training_cutoff: null, reasons: ['validation_not_passed'] },
  instruments: [{ instrument_id: 'okx:BTC-USDT-SWAP', symbol: 'BTCUSDT', as_of: null, status: 'unavailable', model_version: null,
    probabilities: null, reference_probabilities: null, tail: { up_3pct: null, down_3pct: null, up_5pct: null, down_5pct: null },
    crowding: { long: null, short: null }, state: 'unknown', metrics: [], alerts: [], gaps: ['source_missing'] }] })
it('仅GET读取，带cookie和no-store，保留未知不填零', async () => {
  const fetch = vi.fn(async () => new Response(JSON.stringify(sample()))); vi.stubGlobal('fetch', fetch)
  expect((await positioningOverviewApi.read()).instruments[0].crowding.long).toBeNull()
  const [url, options] = fetch.mock.calls[0] as unknown as [string, RequestInit]
  expect(url).toBe('/v1/decision-settings/research/positioning'); expect(options.credentials).toBe('include'); expect(options.cache).toBe('no-store')
  expect(options.method ?? 'GET').toBe('GET')
})
it('响应owner不符及请求中途owner变化均拒绝', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ...sample(), owner_id: 'foreign' }))))
  await expect(positioningOverviewApi.read()).rejects.toThrow('owner_changed')
  vi.stubGlobal('fetch', vi.fn(async () => { owner = 'second'; return new Response(JSON.stringify(sample())) }))
  await expect(positioningOverviewApi.read()).rejects.toThrow('owner_changed')
})
it('拒绝非有限数值、非法尾部、重复标的及概率合计不为1', () => {
  for (const patch of [{ tail: { up_3pct: NaN, down_3pct: null, up_5pct: null, down_5pct: null } },
    { probabilities: { up: 0.6, neutral: 0.3, down: 0.3 } }, { crowding: { long: 1.1, short: 0 } }]) {
    const value = sample(); Object.assign(value.instruments[0], patch)
    expect(positioningOverviewSchema.safeParse(value).success).toBe(false)
  }
  const duplicate = sample(); duplicate.instruments.push(duplicate.instruments[0]); expect(positioningOverviewSchema.safeParse(duplicate).success).toBe(false)
})

const sourceErrors = ['provider_timeout', 'provider_rate_limited', 'provider_upstream_unavailable',
  'provider_request_rejected', 'provider_transport_unavailable', 'provider_output_invalid'] as const
const sourceMetric = () => ({ venue: 'binance', metric: 'oi_value', value: null, status: 'error',
  period_end: null, fetched_at: '2026-11-01T00:00:00Z', source_url: 'https://example.test/open-interest' })
function metricSnapshot(metric: object) {
  const value = sample(); Object.assign(value.instruments[0], { metrics: [metric] }); return value
}
it.each(sourceErrors)('来源指标保留已知失败分类%s与原始响应引用', error_code => {
  const metric = { ...sourceMetric(), error_code, raw_sha256: 'a'.repeat(64) }
  const result = positioningOverviewSchema.parse(metricSnapshot(metric)).instruments[0].metrics[0]
  expect(result).toEqual(metric); expect(result.value).toBeNull(); expect(result.status).toBe('error')
})
it('旧指标缺少分类仍可读，新记录的空分类和空响应引用保持未知', () => {
  const legacy = sourceMetric()
  expect(positioningOverviewSchema.parse(metricSnapshot(legacy)).instruments[0].metrics[0]).toEqual(legacy)
  const unknown = { ...legacy, error_code: null, raw_sha256: null }
  expect(positioningOverviewSchema.parse(metricSnapshot(unknown)).instruments[0].metrics[0]).toEqual(unknown)
})
it('v2双源观测也接收同一严格指标分类，不改变部分覆盖及原值', () => {
  const metric = { ...sourceMetric(), status: 'partial', value: '2.5', error_code: null, raw_sha256: 'b'.repeat(64) }
  const value = overview(); Object.assign(value.instruments[0], { metrics: [metric] })
  expect(positioningOverviewSchema.parse(value).instruments[0].metrics[0]).toEqual(metric)
})
it.each([{ error_code: 'HTTP451' }, { error_code: 'provider_unknown' }, { error_code: 451 },
  { raw_sha256: 'a'.repeat(63) }, { raw_sha256: 'A'.repeat(64) }, { raw_sha256: 'g'.repeat(64) },
  { raw_sha256: 123 }, { error_message: 'private raw provider message' }])('拒绝越界来源分类、坏原始响应引用与自由错误原文%j', patch => {
  expect(positioningOverviewSchema.safeParse(metricSnapshot({ ...sourceMetric(), ...patch })).success).toBe(false)
})
