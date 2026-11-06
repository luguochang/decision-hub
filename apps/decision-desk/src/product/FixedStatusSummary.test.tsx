// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { OperationsOverview } from '../api/types'
import { saveSettingsSelection, settingsApi } from '../api/decisionSettings'
import type { PositioningOverview } from '../api/positioningOverview'
import { perpetualResearchSchedules, type ScheduleView } from '../api/perpetualResearchSchedules'
import type { AnalysisRecordsState, AnalysisRowValue } from './AnalysisRecords'
import type { AnalysisRecord } from './analysisRecordsApi'
import { FixedStatusSummary } from './FixedStatusSummary'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const partition = { account_kind: 'user_declared' as const, account_id: 'declared', instrument_id: 'okx:BTC-USDT-SWAP' as const, profile_ref: 'profile' }
const at = '2026-11-01T00:00:00Z'
const rows = (id = 'old'): AnalysisRowValue[] => [{ run: { run_id: id, status: 'completed', artifact_id: 'artifact', created_at: at, updated_at: at }, detail: {
  owner_id: 'owner', run_id: id, partition, instrument_id: partition.instrument_id, horizon: '4h',
  published_at: '2026-11-01T00:30:00Z', forecast_as_of: at, forecast_window_start: '2026-11-01T00:30:00Z', forecast_window_end: '2026-11-01T04:30:00Z',
  valid_until: '2026-11-01T04:00:00Z', final_probabilities: [{ outcome_id: 'up', value: '.4' }, { outcome_id: 'neutral', value: '.2' }, { outcome_id: 'down', value: '.4' }],
} } as AnalysisRowValue]
const records = (values = rows(), owner: string | null = 'owner') => ({ rows: values, owner, epoch: 0, runs: { isLoading: false, isError: false } } as AnalysisRecordsState)
const view = (state: ScheduleView['state'] = 'not_enabled', horizon = '4h') => ({ schema_version: 'perpetual-research-schedule-view.v1', owner_id: 'owner', partition,
  horizon, state, state_version: 0, revision: null, receipt: null, next_due_at: null, last_slot: null, missed_slots: 0 })
let signedOwner = 'owner'
beforeEach(() => {
  signedOwner = 'owner'
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-11-05T00:00:00Z'))
  vi.spyOn(settingsApi, 'session').mockImplementation(() => ({ owner_id: signedOwner, csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
  saveSettingsSelection('owner', partition)
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(view()), { status: 200 })))
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); sessionStorage.clear() })
async function mount(state = records(), snapshot: PositioningOverview | null = null, operations?: OperationsOverview) {
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host), client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  async function render(value = state, failed = false) {
    await act(async () => root.render(<QueryClientProvider client={client}><FixedStatusSummary key={`${value.owner}:${value.epoch}`} records={value} snapshot={snapshot} snapshotFailed={failed} operations={{ data: operations }} /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 25)) })
  }
  await render()
  return { host, client, render, async close() { await act(async () => root.unmount()); client.clear(); host.remove() },
    async choose(label: string, value: string) { await act(async () => { const select = host.querySelector<HTMLSelectElement>(`[aria-label="${label}"]`)!; select.value = value; select.dispatchEvent(new Event('change', { bubbles: true })) }); await act(async () => { await new Promise(resolve => setTimeout(resolve, 25)) }) } }
}

it('无计划的真实读取只有GET，未启用无下次时间，页面不创建账户或研究', async () => {
  const page = await mount()
  try {
    expect(page.host.textContent).toContain('周期研究未启用')
    const headline = page.host.querySelector('[data-fixed-status-headline]')
    expect(headline).not.toBeNull()
    expect(headline!.textContent).toContain('周期研究未启用')
    expect(page.host.textContent).toContain('下次计划：无')
    const calls = vi.mocked(fetch).mock.calls
    expect(calls.length).toBeGreaterThan(0)
    expect(calls.every(([url, init]) => String(url).includes('/schedules/current?') && (init?.method ?? 'GET') === 'GET')).toBe(true)
    expect(page.host.querySelectorAll('button')).toHaveLength(0)
  } finally { await page.close() }
})

it('心跳在线离线过期分别可见，查询时点更新不掩盖旧数据和部分失败', async () => {
  const metric = (status: 'ok' | 'error', value: string | null) => ({ status, value, venue: 'okx', metric: value ? 'oi_value' : 'funding_rate' })
  const snapshot = { owner_id: 'owner', schema_version: 'positioning-overview.v1', as_of: '2026-11-05T00:00:00Z', model: { status: 'not_qualified' }, instruments: [
    { symbol: 'BTCUSDT', as_of: at, status: 'not_qualified', gaps: ['positioning_snapshot_stale', 'missing_funding'], metrics: [metric('ok', '2'), metric('error', null)] },
    { symbol: 'ETHUSDT', as_of: at, status: 'unknown', gaps: [], metrics: [metric('error', null)] },
  ] } as unknown as PositioningOverview
  const operations = { checked_at: at, services: [
    { service_id: 'hub-api', status: 'online', heartbeat_at: at }, { service_id: 'hub-realtime-worker', status: 'stale', heartbeat_at: at },
    { service_id: 'hub-research-worker', status: 'offline', heartbeat_at: null },
  ] } as OperationsOverview
  const page = await mount(records(), snapshot, operations)
  try {
    const text = page.host.textContent!
    for (const label of ['在线', '离线', '心跳过期', '数据已陈旧', '成功 1 / 已记录 2', '失败 1', '模型未通过验证', '缺口 2 项']) expect(text).toContain(label)
    const btc = page.host.querySelector('[data-sampling-symbol="BTCUSDT"]')!
    expect(btc.textContent).toContain('2026/11/1')
    expect(btc.textContent).not.toContain('2026/11/5')
  } finally { await page.close() }
})

it('较新详情未知时不把旧发表冒称最新，仍保留可核验历史', async () => {
  const values = [...rows(), { run: { run_id: 'unknown-new', status: 'failed', artifact_id: null, created_at: '2026-11-04T00:00:00Z' } } as AnalysisRowValue]
  const page = await mount(records(values))
  try {
    expect(page.host.textContent).toContain('较新研究范围尚未核验')
    expect(page.host.textContent).toContain('最新覆盖未确认')
    expect(page.host.querySelector('[data-published-run="old"]')).not.toBeNull()
  } finally { await page.close() }
})

it('较早创建但未核验的artifact可能更晚发表，已读概率仍标历史且保留原值', async () => {
  const values = [...rows(), { run: { run_id: 'older-created-unread-publication',
    status: 'completed', artifact_id: 'unread-artifact', created_at: '2026-10-30T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z' } } as AnalysisRowValue]
  const page = await mount(records(values))
  try {
    const publication = page.host.querySelector('[data-published-run="old"]')!
    expect(publication).not.toBeNull()
    expect(publication.querySelector('strong')?.textContent).toContain('已核验历史发表（最新覆盖未确认）')
    expect(publication.textContent).toContain('40%')
    expect(publication.querySelector('strong')?.textContent).not.toContain('最近已核验发表')
  } finally { await page.close() }
})

it('切换币或期限不会沿用前一个账户的概率或周期，owner变化立即隐藏旧原件', async () => {
  const page = await mount()
  try {
    expect(page.host.textContent).toContain('40%')
    await page.choose('摘要标的', 'ETH')
    expect(page.host.textContent).not.toContain('40%')
    expect(page.host.textContent).toContain('周期状态未核验')
    await page.choose('摘要标的', 'BTC')
    await page.choose('摘要预测期限', '24h')
    expect(page.host.textContent).not.toContain('40%')
    expect(page.host.textContent).toContain('周期状态未知')
    signedOwner = 'second-owner'
    await page.render(records(rows(), signedOwner))
    expect(page.host.querySelector('[data-published-run]')).toBeNull()
    expect(page.host.textContent).not.toContain('declared')
  } finally { await page.close() }
})

it('兼容旧分析缺时点字段且不同账户原件不混用，不倒推发表或窗口', async () => {
  const legacy = rows('legacy')
  const detail = legacy[0].detail!
  delete detail.partition; delete detail.published_at; delete detail.forecast_as_of; delete detail.forecast_window_start; delete detail.forecast_window_end
  legacy.push({ ...rows('other-account')[0], detail: { ...rows()[0].detail, partition: { ...partition, account_id: 'other' } } as AnalysisRecord })
  const page = await mount(records(legacy))
  try {
    expect(page.host.querySelector('[data-published-run="legacy"]')).not.toBeNull()
    expect(page.host.querySelector('[data-published-run="other-account"]')).toBeNull()
    expect(page.host.textContent).toContain('发表：未知')
    expect(page.host.textContent).toContain('预测窗口未知')
    expect(page.host.textContent).toContain('账户分区未保存')
  } finally { await page.close() }
})

it('已暂停的旧next_due不冒下一次，事件槽保留计划时点而不称完成时间', async () => {
  vi.spyOn(perpetualResearchSchedules, 'current').mockResolvedValue({ ...view('paused'), next_due_at: '2026-11-02T00:00:00Z',
    last_slot: { request_id: 'event-slot', status: 'queued', run_id: 'event-run', run_status: 'failed', error_code: 'budget_limit',
      protocol_version: 'risk-research-request.perpetual-motives.v2', scheduled_at: '2026-11-01T01:00:00Z', trigger_kind: 'perpetual_event' } } as ScheduleView)
  const page = await mount()
  try {
    for (const label of ['周期研究已暂停', '下次计划：无', '最近事件槽', 'budget_limit']) expect(page.host.textContent).toContain(label)
    expect(page.host.querySelector('a[href="#/runs?run=event-run"]')).not.toBeNull()
    expect(page.host.textContent).not.toContain('完成时间')
  } finally { await page.close() }
})

it('已启用但协议不支持的槽位不冒研究成功或等待正常执行', async () => {
  vi.spyOn(perpetualResearchSchedules, 'current').mockResolvedValue({ ...view('active'), next_due_at: '2026-11-05T01:00:00Z',
    last_slot: { request_id: 'unsupported', status: 'unsupported_protocol', run_id: null, run_status: null, error_code: null,
      protocol_version: 'unsupported', scheduled_at: null, trigger_kind: 'perpetual_periodic' } } as ScheduleView)
  const page = await mount()
  try {
    expect(page.host.textContent).toContain('周期研究已启用')
    expect(page.host.textContent).toContain('协议暂不支持')
    expect(page.host.textContent).not.toContain('最近计划槽：未知 · 研究完成')
  } finally { await page.close() }
})

it('已保存BTC切到无匹配设置的ETH时不并入两个其他账户及profile的概率或失败', async () => {
  const ethPublished = rows('eth-other-account')[0]
  ethPublished.detail = { ...ethPublished.detail!, instrument_id: 'okx:ETH-USDT-SWAP',
    partition: { ...partition, instrument_id: 'okx:ETH-USDT-SWAP', account_id: 'eth-account-a', profile_ref: 'eth-profile-a' },
    final_probabilities: [{ outcome_id: 'up', value: '.77' }, { outcome_id: 'neutral', value: '.13' }, { outcome_id: 'down', value: '.1' }] }
  const ethFailure = rows('eth-other-failure')[0]
  ethFailure.run = { ...ethFailure.run, status: 'failed', artifact_id: null, created_at: '2026-11-02T00:00:00Z' }
  ethFailure.detail = { ...ethFailure.detail!, instrument_id: 'okx:ETH-USDT-SWAP',
    partition: { ...partition, instrument_id: 'okx:ETH-USDT-SWAP', account_id: 'eth-account-b', profile_ref: 'eth-profile-b' },
    final_probabilities: null, error_code: 'other_account_failure' }
  const page = await mount(records([...rows(), ethPublished, ethFailure]))
  try {
    await page.choose('摘要标的', 'ETH')
    expect(page.host.querySelector('[data-published-run]')).toBeNull()
    expect(page.host.querySelector('[data-failed-run]')).toBeNull()
    expect(page.host.textContent).not.toContain('77%')
    expect(page.host.textContent).not.toContain('other_account_failure')
    expect(page.host.textContent).toContain('周期状态未核验')
  } finally { await page.close() }
})

it('无匹配账户时旧无partition记录仅标历史参考，不冒称账户已核验发表', async () => {
  const legacy = rows('legacy-eth')
  legacy[0].detail!.instrument_id = 'okx:ETH-USDT-SWAP'
  delete legacy[0].detail!.partition
  const page = await mount(records(legacy))
  try {
    await page.choose('摘要标的', 'ETH')
    const publication = page.host.querySelector('[data-published-run="legacy-eth"]')!
    expect(publication).not.toBeNull()
    expect(publication.querySelector('strong')?.textContent).toContain('历史参考（账户分区未保存）')
    expect(publication.textContent).not.toContain('已核验发表')
  } finally { await page.close() }
})

it('固定采样区明确下次时间未知，不从快照或页面读取时点推算', async () => {
  const snapshot = { owner_id: 'owner', schema_version: 'positioning-overview.v1', as_of: '2026-11-05T00:00:00Z',
    model: { status: 'not_qualified' }, instruments: [] } as unknown as PositioningOverview
  const page = await mount(records(), snapshot)
  try {
    const sampling = Array.from(page.host.querySelectorAll('article')).find(article => article.querySelector('h3')?.textContent === '免费行情采样')!
    expect(sampling.textContent).toContain('下一次采样：未知')
    expect(sampling.textContent).not.toContain('08:05')
  } finally { await page.close() }
})

it('同分区坏报告原件与最后好历史概率和最近研究失败同时可见，不泄漏文件路径', async () => {
  const bad = rows('bad-original')[0]
  bad.run = { ...bad.run, created_at: '2026-11-02T00:00:00Z' }
  bad.detail = { ...bad.detail!, final_probabilities: null, published_at: null, report_error: 'FileNotFoundError' }
  const failure = rows('latest-failed')[0]
  failure.run = { ...failure.run, status: 'failed', artifact_id: null, created_at: '2026-11-03T00:00:00Z' }
  failure.detail = { ...failure.detail!, final_probabilities: null, error_code: 'provider_quota' }
  const page = await mount(records([...rows(), bad, failure]))
  try {
    expect(page.host.querySelector('[data-published-run="old"]')?.textContent).toContain('40%')
    const reportFailure = page.host.querySelector('[data-report-failed-run="bad-original"]')!
    expect(reportFailure).not.toBeNull()
    expect(reportFailure.textContent).toContain('报告原件核验失败')
    expect(reportFailure.textContent).toContain('资料缺失')
    expect(reportFailure.textContent).toContain('FileNotFoundError')
    expect(reportFailure.querySelector('a')?.getAttribute('href')).toBe('#/report?run=bad-original')
    expect(page.host.querySelector('[data-failed-run="latest-failed"]')).not.toBeNull()
    expect(page.host.textContent).not.toContain('thresholds.v1.yaml')
  } finally { await page.close() }
})

it('metadata已核分区的旧artifact仍未核发表时间，已读概率保持最新覆盖未知', async () => {
  const pending = rows('metadata-only')[0]
  pending.run = { ...pending.run, created_at: '2026-10-30T00:00:00Z' }
  pending.detail = { ...pending.detail!, read_scope: 'metadata_only', final_probabilities: null,
    published_at: null } as AnalysisRecord
  const page = await mount(records([...rows(), pending]))
  try {
    expect(page.host.querySelector('[data-published-run="old"] strong')?.textContent).toContain('最新覆盖未确认')
    expect(page.host.textContent).toContain('报告原件仍待核验')
  } finally { await page.close() }
})


it('认证额度拒绝在固定摘要显示时点并保留原失败码，不推断余额', async () => {
  const row = rows('quota')[0]
  row.run.status = 'failed'; row.run.artifact_id = null
  row.detail = { ...row.detail, run_status: 'failed', error_code: 'dsh_turn_error', final_probabilities: null,
    failure_cause: { code: 'provider_credits_rejected', known_at: at,
      source_ref: { output_id: 'model_finish_' + 'a'.repeat(40), payload_hash: 'b'.repeat(64) } } } as AnalysisRecord
  const page = await mount(records([row]))
  try {
    expect(page.host.textContent).toContain('推理通道／上游报告额度不足')
    expect(page.host.textContent).toContain('服务商账户余额未独立核验')
    expect(page.host.textContent).toContain('dsh_turn_error')
    expect(page.host.textContent).toContain('记录时点：2026/11/1')
    expect(page.host.querySelector('[data-published-run]')).toBeNull()
    signedOwner = 'another'
    await page.render(records([row], signedOwner))
    expect(page.host.textContent).not.toContain('推理通道／上游报告额度不足')
  } finally { await page.close() }
})

it('泛化失败码无法证明额度拒绝，继续显示额度未知', async () => {
  const row = rows('unknown-quota')[0]
  row.run.status = 'failed'; row.run.artifact_id = null
  row.detail = { ...row.detail, run_status: 'failed', error_code: 'dsh_turn_error', final_probabilities: null } as AnalysisRecord
  const page = await mount(records([row]))
  try {
    expect(page.host.textContent).toContain('当前额度未核验')
    expect(page.host.textContent).not.toContain('推理通道／上游报告额度不足')
  } finally { await page.close() }
})

it('认证连接失败在固定摘要给出模型网络检查提示，保留失败码且不推断额度或地域', async () => {
  const row = rows('transport')[0]
  row.run.status = 'failed'; row.run.artifact_id = null
  row.detail = { ...row.detail, run_status: 'failed', error_code: 'dsh_turn_error', final_probabilities: null,
    failure_cause: { code: 'provider_transport_failed', known_at: at,
      source_ref: { output_id: 'model_finish_' + 'a'.repeat(40), payload_hash: 'b'.repeat(64) } } } as AnalysisRecord
  const page = await mount(records([row]))
  try {
    expect(page.host.textContent).toContain('模型连接失败')
    expect(page.host.textContent).toContain('检查当前模型网络或代理')
    expect(page.host.textContent).toContain('dsh_turn_error')
    expect(page.host.textContent).toContain('记录时点：2026/11/1')
    expect(page.host.textContent).toContain('当前额度未核验')
    expect(page.host.textContent).not.toMatch(/额度不足|余额不足|地域/)
    expect(page.host.querySelector('[data-published-run]')).toBeNull()
    const link = Array.from(page.host.querySelectorAll('a')).find(item => item.textContent === '核对连接失败原任务')
    expect(link?.getAttribute('href')).toBe('#/runs?run=transport')
    signedOwner = 'another'
    await page.render(records([row], signedOwner))
    expect(page.host.textContent).not.toContain('模型连接失败')
  } finally { await page.close() }
})

it('较新未知失败覆盖旧连接失败，不保留旧连接结论', async () => {
  const older = rows('old-transport')[0], latest = rows('new-unknown')[0]
  older.run = { ...older.run, status: 'failed', artifact_id: null }
  older.detail = { ...older.detail, error_code: 'dsh_turn_error', final_probabilities: null,
    failure_cause: { code: 'provider_transport_failed', known_at: at,
      source_ref: { output_id: 'model_finish_' + 'a'.repeat(40), payload_hash: 'b'.repeat(64) } } } as AnalysisRecord
  latest.run = { ...latest.run, status: 'failed', artifact_id: null, created_at: '2026-11-02T00:00:00Z' }
  latest.detail = { ...latest.detail, error_code: 'dsh_turn_error', final_probabilities: null } as AnalysisRecord
  const page = await mount(records([older, latest]))
  try {
    expect(page.host.querySelector('[data-failed-run="new-unknown"]')).not.toBeNull()
    expect(page.host.textContent).not.toContain('模型连接失败')
    expect(page.host.textContent).toContain('当前额度未核验')
  } finally { await page.close() }
})
