// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { settingsApi } from '../api/decisionSettings'
import { saveSettingsSelection } from '../api/decisionSettings'
import { perpetualAdviceApi, type PerpetualAdviceSelection, type PerpetualAdviceView } from '../api/perpetualAdvice'
import type { DecisionSettingsCurrentViewV1 } from '../api/decisionSettings'
import fixture from '../../../../artifacts/d2-perp-advice-ui/pure-presentation-fixture.json'
import * as basis from '../api/perpetualForecastBasis'
import type { ResearchRunView } from '../api/types'
import { ProductPages } from './ProductPages'
import { AnalysisRecordsTable } from './AnalysisRecords'
import { analysisRecordsApi, type AnalysisRecord } from './analysisRecordsApi'
import { perpetualResearchSchedules, type ScheduleView } from '../api/perpetualResearchSchedules'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
vi.mock('./RiskDashboard', () => ({ RiskDashboard: () => null }))
const probabilities = [{ outcome_id: 'up', value: '0.4' }, { outcome_id: 'neutral', value: '0.2' }, { outcome_id: 'down', value: '0.4' }] as const
const run = (id: string, status = 'completed', date = '2026-11-01T00:00:00Z') => ({ run_id: id, status,
  created_at: date, updated_at: date, artifact_id: status === 'failed' ? null : 'artifact', event_title: 'BTC研究', admission_origin: 'manual' } as ResearchRunView)
const record = (id: string): AnalysisRecord => ({ owner_id: 'owner', run_id: id, instrument_id: 'okx:BTC-USDT-SWAP', horizon: '4h',
  admission_ref: null, baseline_probabilities: [...probabilities], final_probabilities: [...probabilities], action: { action: 'no_change', target_side: 'flat' },
  reason: '证据尚不支持新增风险', valid_until: '2026-11-01T04:00:00Z', gaps: [], error_code: null, report_error: null, score_error: null, score: null })
const positioning = { status: 'qualified', model_version: 'm1', probabilities: { up: 0.6, neutral: 0.2, down: 0.2 },
  tail: { up_3pct: null, down_3pct: 0.12, up_5pct: null, down_5pct: null }, crowding: { long: 0.9, short: 0.8 },
  state: 'A', as_of: '2026-11-01T00:00:00Z', input_sha256: 'a'.repeat(64), reason: null }
let owner: string | null
beforeEach(() => {
  owner = null
  vi.spyOn(settingsApi, 'session').mockImplementation(() => owner ? ({ owner_id: owner, csrf_token: 'private', expires_at: '2099-01-01T00:00:00Z' }) : null)
  vi.spyOn(api, 'operations').mockImplementation(() => new Promise<never>(() => undefined))
  vi.spyOn(api, 'researchHome').mockResolvedValue({ latest_report: null, latest_run: null, latest_report_at: null,
    latest_report_headline: null, active_runs: [], active_count: 0, generated_at: '2026-11-01T00:00:00Z' })
  vi.spyOn(api, 'macroEvents').mockResolvedValue([])
  vi.spyOn(analysisRecordsApi, 'runs').mockResolvedValue([])
  vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 503 })))
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); sessionStorage.clear() })
async function render(value: React.ReactNode, verify: (host: HTMLDivElement) => void | Promise<void>) {
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host), client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  try { await act(async () => root.render(<QueryClientProvider client={client}>{value}</QueryClientProvider>)); await act(async () => { await new Promise(resolve => setTimeout(resolve, 90)) }); await verify(host) }
  finally { await act(async () => root.unmount()); client.clear(); host.remove() }
}
it('未配对及空数据首页仍保留四个固定区域和三列概率，不挂手动模拟交易控件', async () => {
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    for (const id of ['signal-latest', 'signal-market', 'signal-events', 'signal-history']) expect(host.querySelector(`#${id}`)?.querySelector('h2')).not.toBeNull()
    expect(host.querySelector('#signal-latest')?.textContent).toContain('尚无研究')
    expect(host.querySelector('#signal-latest')?.textContent).toContain('条件模型')
    expect(host.querySelector('#signal-market')?.textContent).toContain('宏观流动性')
    expect(host.querySelector('#signal-latest')?.textContent).not.toContain('手动模拟')
    expect(host.querySelectorAll('nav[aria-label="研究固定区域"] button')).toHaveLength(4)
  })
})
it('来源请求失败仍保留市场区域，未知风险不补零', async () => {
  owner = 'owner'
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const market = host.querySelector('#signal-market')!
    expect(market).not.toBeNull(); expect(market.textContent).toContain('读取失败')
    expect(market.textContent).toContain('未知'); expect(market.querySelectorAll('[role="meter"]')).toHaveLength(0)
    expect(Array.from(market.querySelectorAll('.signal-tail strong')).map(node => node.textContent)).toEqual(['未知', '未知', '未知', '未知'])
  })
})
it('最近一次失败不会被上一份完成研究替换，owner切换立即隐藏旧分析', async () => {
  owner = 'owner'
  vi.mocked(analysisRecordsApi.runs).mockResolvedValue([run('old'), run('latest', 'failed', '2026-11-02T00:00:00Z')])
  vi.spyOn(analysisRecordsApi, 'read').mockImplementation(async id => ({ ...record(id), owner_id: owner!,
    ...(id === 'latest' ? { final_probabilities: null, action: null, reason: null, error_code: 'provider_timeout' } : { reason: '旧owner私有依据' }) }))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, async host => {
    const latest = host.querySelector('#signal-latest')!
    expect(latest.textContent).toContain('研究失败'); expect(latest.querySelector('[data-latest-run]')?.getAttribute('data-latest-run')).toBe('latest')
    expect(latest.textContent).toContain('上一份历史研究')
    await act(async () => { owner = null; window.dispatchEvent(new Event('decision-hub-settings-session-unavailable')) })
    expect(host.textContent).not.toContain('旧owner私有依据')
  })
})
it('分析详情的原始running状态在首页与桌面窄屏历史均显示研究中', async () => {
  owner = 'owner'
  vi.mocked(analysisRecordsApi.runs).mockResolvedValue([{ ...run('inflight', 'researching'), artifact_id: null }])
  vi.spyOn(analysisRecordsApi, 'read').mockResolvedValue({ ...record('inflight'), run_status: 'running',
    baseline_probabilities: null, final_probabilities: null, action: null, reason: null, valid_until: null })
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const latest = host.querySelector('[data-latest-run="inflight"]')!
    expect(latest.querySelector('strong')?.textContent).toBe('研究中')
    expect(latest.textContent).not.toContain('状态待核对')
    expect(host.querySelector('[data-run-id="inflight"]')?.textContent).toContain('研究中')
    expect(host.querySelector('.analysis-mobile-card h3')?.textContent).toContain('研究中')
  })
})
it('首页评分显示四位小数并可查看原精度', async () => {
  const value = record('scored'); value.score = { status: 'observed', result: { actual_category: 'down', actual_return_fraction: '-0.005',
    multiclass_brier: '0.56', log_loss: { status: 'finite', value: '0.916290731874', reason: null },
    base_rate_comparison: { base_rate_brier: '0.48', brier_skill: '-0.1666666667' } } }
  await render(<AnalysisRecordsTable rows={[{ run: run('scored'), detail: value }]} />, host => {
    for (const text of ['Brier 0.5600', 'log loss 0.9163', '技能 -0.1667']) expect(host.textContent).toContain(text)
    expect(host.querySelector('details[data-score-original]')?.textContent).toContain('0.916290731874')
  })
})
it.each(['qualified', 'not_qualified', 'unavailable'])('共享条件模型schema接受%s，拒绝非法概率和尾部', status => {
  const schema = (basis as unknown as { positioningSchema?: { safeParse: (value: unknown) => { success: boolean } } }).positioningSchema
  expect(schema?.safeParse({ ...positioning, status }).success).toBe(true)
  expect(schema?.safeParse({ ...positioning, probabilities: { up: 0.8, neutral: 0.2, down: 0.2 } }).success).toBe(false)
  expect(schema?.safeParse({ ...positioning, tail: { ...positioning.tail, down_3pct: Infinity } }).success).toBe(false)
})
it('深链接和区域导航保留原hash路由，定位到对应区块', async () => {
  const scroll = vi.fn(); Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scroll })
  try {
    await render(<ProductPages scene="home" params={new URLSearchParams({ focus: 'signal-market' })} onNavigate={vi.fn()} />, host => {
      expect(scroll).toHaveBeenCalledWith({ block: 'start' })
      const buttons = host.querySelectorAll<HTMLButtonElement>('nav[aria-label="研究固定区域"] button')
      buttons[3].click(); expect(scroll).toHaveBeenLastCalledWith({ behavior: 'smooth', block: 'start' })
      expect(host.querySelector('a[href="#/home?focus=signal-latest"]')).not.toBeNull()
      expect(host.querySelector('a[href="#signal-latest"]')).toBeNull()
    })
  } finally { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') }
})
it('当前建议仅显示保存设置的对应标的，切换到未保存标的不会沿用前一个账户建议', async () => {
  owner = fixture.selection.owner_id
  saveSettingsSelection(owner, (fixture.selection as PerpetualAdviceSelection).partition)
  vi.spyOn(settingsApi, 'current').mockResolvedValue({ state_version: fixture.selection.settings_state_version, revision: {
    owner_id: owner, operation: 'upsert', values: {}, partition: fixture.selection.partition,
    revision_id: fixture.selection.settings_revision.ref, payload_hash: fixture.selection.settings_revision.hash,
  } } as unknown as DecisionSettingsCurrentViewV1)
  vi.spyOn(perpetualAdviceApi, 'current').mockResolvedValue(fixture.value as PerpetualAdviceView)
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, async host => {
    const current = host.querySelector('[aria-label="当前已发布建议"]')!
    expect(current.textContent).toContain('已发布'); expect(current.querySelector('a[href*="run="]')).not.toBeNull()
    const eth = Array.from(host.querySelectorAll<HTMLButtonElement>('[aria-label="研究标的"] button')).find(button => button.textContent === 'ETH')!
    await act(async () => eth.click())
    expect(current.textContent).toContain('当前建议未知'); expect(current.querySelector('a[href*="run="]')).toBeNull()
  })
})
it('模型未通过仍完整显示回退基准、条件参考、百分点差距与门禁原因', async () => {
  owner = 'owner'
  const snapshot = { schema_version: 'positioning-overview.v1', owner_id: owner, as_of: '2026-11-01T00:00:00Z',
    model: { status: 'not_qualified', model_version: 'm1', training_cutoff: '2026-10-01T00:00:00Z', reasons: ['bootstrap_not_passed'] },
    instruments: [{ instrument_id: 'okx:BTC-USDT-SWAP', symbol: 'BTCUSDT', as_of: '2026-11-01T00:00:00Z', status: 'not_qualified', model_version: 'm1',
      probabilities: { up: 0.4, neutral: 0.2, down: 0.4 }, reference_probabilities: { up: 0.6, neutral: 0.2, down: 0.2 }, tail: positioning.tail,
      crowding: positioning.crowding, state: 'A', metrics: [], alerts: [], gaps: [] }] }
  vi.stubGlobal('fetch', vi.fn(async input => new Response(JSON.stringify(String(input).endsWith('/positioning') ? snapshot : {}), { status: String(input).endsWith('/positioning') ? 200 : 503 })))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const market = host.querySelector('#signal-market')!
    expect(market.textContent).toContain('回退基准率'); expect(market.textContent).toContain('条件参考估计')
    expect(market.textContent).toContain('+20.00'); expect(market.textContent).toContain('按月块抽样')
    expect(market.querySelector('[data-model-comparison]')?.textContent).toContain('60%')
    expect(market.querySelector('[data-model-comparison]')?.textContent).toContain('40%')
  })
})
it('推理状态仍为not_qualified但带snapshot_stale缺口时明确显示数据陈旧', async () => {
  owner = 'owner'
  const snapshot = { schema_version: 'positioning-overview.v1', owner_id: owner, as_of: '2026-11-01T00:00:00Z',
    model: { status: 'not_qualified', model_version: 'm1', training_cutoff: null, reasons: [] },
    instruments: [{ instrument_id: 'okx:BTC-USDT-SWAP', symbol: 'BTCUSDT', as_of: '2026-10-30T00:00:00Z', status: 'not_qualified', model_version: 'm1',
      probabilities: { up: 0.4, neutral: 0.2, down: 0.4 }, reference_probabilities: null, tail: positioning.tail,
      crowding: positioning.crowding, state: 'A', metrics: [], alerts: [], gaps: ['positioning_snapshot_stale'] }] }
  vi.stubGlobal('fetch', vi.fn(async input => new Response(JSON.stringify(String(input).endsWith('/positioning') ? snapshot : {}), { status: String(input).endsWith('/positioning') ? 200 : 503 })))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const alerts = Array.from(host.querySelectorAll('#signal-market [role="alert"]'))
    expect(alerts.some(node => node.textContent?.includes('数据已陈旧'))).toBe(true)
    expect(host.querySelector('#signal-market')?.textContent).toContain('条件模型未通过验证')
  })
})

const alertSnapshot = (state: string) => ({ schema_version: 'positioning-overview.v1', owner_id: 'owner', as_of: '2026-11-01T01:00:00Z',
  model: { status: 'not_qualified', model_version: 'm1', training_cutoff: null, reasons: [] },
  instruments: [{ instrument_id: 'okx:BTC-USDT-SWAP', symbol: 'BTCUSDT', as_of: '2026-11-01T01:00:00Z', status: 'not_qualified', model_version: 'm1',
    probabilities: null, reference_probabilities: null, tail: positioning.tail, crowding: positioning.crowding, state: 'unknown', metrics: [], gaps: [],
    alerts: [{ rule_id: 'data.stale', state, observed_at: '2026-11-01T00:00:00Z', message: '主要交易所数据曾超时，请核对采集。' }] }] })
const metricSnapshot = (metric: object) => {
  const value = alertSnapshot('active'); Object.assign(value.instruments[0], { metrics: [metric] }); return value
}
const failedSourceMetric = () => ({ venue: 'binance', metric: 'oi_value', status: 'error', value: null,
  period_end: null, fetched_at: '2026-11-01T00:00:00Z', source_url: 'https://example.test/open-interest' })
function sourceResponse(value: unknown) {
  vi.stubGlobal('fetch', vi.fn(async input => new Response(JSON.stringify(String(input).endsWith('/positioning') ? value : {}), { status: String(input).endsWith('/positioning') ? 200 : 503 })))
}
it.each([
  ['provider_timeout', '来源请求超时'], ['provider_rate_limited', '来源请求频率受限'],
  ['provider_upstream_unavailable', '来源上游暂不可用'], ['provider_request_rejected', '来源拒绝本次请求'],
  ['provider_transport_unavailable', '来源连接不可用'], ['provider_output_invalid', '来源返回内容不符合要求'],
])('首页来源失败%s有中文原因、空值和原始响应引用，不推断HTTP状态', async (error_code, label) => {
  owner = 'owner'
  sourceResponse(metricSnapshot({ ...failedSourceMetric(), error_code, raw_sha256: 'd'.repeat(64) }))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const card = host.querySelector('#signal-market .signal-market-metrics article')!
    expect(card.querySelector('strong')?.textContent).toBe('未知')
    expect(card.textContent).toContain(label); expect(card.textContent).toContain('本次读取失败')
    expect(card.textContent).toContain('原始响应 SHA256'); expect(card.textContent).toContain('d'.repeat(64))
    expect(card.textContent).toContain('页面未重新核验其内容')
    expect(card.textContent).not.toMatch(/HTTP\s*451|余额|付费/)
  })
})
it('旧失败指标缺分类仍显示未知；空响应引用不冒充已获得原件', async () => {
  owner = 'owner'
  for (const metric of [failedSourceMetric(), { ...failedSourceMetric(), error_code: null, raw_sha256: null }]) {
    sourceResponse(metricSnapshot(metric))
    await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
      const card = host.querySelector('#signal-market .signal-market-metrics article')!
      expect(card.textContent).toContain('失败原因未知'); expect(card.querySelector('strong')?.textContent).toBe('未知')
      expect(card.textContent).toContain('原始响应引用未知'); expect(card.textContent).not.toContain('原始响应 SHA256')
    })
  }
})
it('部分覆盖保留原数值和覆盖状态，不误标成失败', async () => {
  owner = 'owner'
  sourceResponse(metricSnapshot({ ...failedSourceMetric(), status: 'partial', value: '2.5', error_code: 'provider_timeout', raw_sha256: null }))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const card = host.querySelector('#signal-market .signal-market-metrics article')!
    expect(card.querySelector('strong')?.textContent).toBe('2.5'); expect(card.textContent).toContain('覆盖不完整')
    expect(card.textContent).not.toContain('本次读取失败'); expect(card.textContent).not.toContain('失败原因')
  })
})
it('清算指标的失败同样保留原因和未知值，不把窗口缺失当成零', async () => {
  owner = 'owner'
  sourceResponse(metricSnapshot({ ...failedSourceMetric(), metric: 'liq_long_1h', error_code: 'provider_transport_unavailable', raw_sha256: null }))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const detail = Array.from(host.querySelectorAll('#signal-market details')).find(row => row.querySelector('summary')?.textContent?.includes('1小时多头爆仓'))!
    expect(detail.querySelector('summary')?.textContent).toContain('未知')
    expect(detail.textContent).toContain('来源连接不可用'); expect(detail.textContent).toContain('原始响应引用未知')
    expect(detail.textContent).toContain('未覆盖时不能当零')
  })
})
it.each(['active', 'resolved'])('告警%s只将已知数字字段None显示为未知，保留原文、状态和观测时点', async state => {
  owner = 'owner'
  const value = alertSnapshot(state), message = 'None研究所与名称=NoneOther保持。多头分位=None，空头分位=None，资金费z=None。多头拥挤分位=None，空头拥挤分位=None；账户比分位=None，OI变化分位=None。方向与操作优势未知。'
  value.instruments[0].alerts[0].message = message
  sourceResponse(value)
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const alert = host.querySelector(`#signal-market [data-alert-state="${state}"]`)!
    expect(alert.textContent).toContain('None研究所与名称=NoneOther保持')
    expect(alert.textContent).toContain('多头分位=未知，空头分位=未知，资金费z=未知')
    expect(alert.textContent).toContain('多头拥挤分位=未知，空头拥挤分位=未知；账户比分位=未知，OI变化分位=未知')
    expect(alert.querySelector('time')?.dateTime).toBe('2026-11-01T00:00:00Z')
    expect(alert.textContent).toContain(state === 'active' ? '当前告警' : '已解除')
    expect(value.instruments[0].alerts[0].message).toBe(message)
  })
})
it.each([['active', '当前告警'], ['resolved', '已解除'], ['unrecognized', '状态未知']])('告警%s显示中文状态及原观测时间，解除记录明确标为历史', async (state, label) => {
  owner = 'owner'
  vi.stubGlobal('fetch', vi.fn(async input => new Response(JSON.stringify(String(input).endsWith('/positioning') ? alertSnapshot(state) : {}), { status: String(input).endsWith('/positioning') ? 200 : 503 })))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const region = host.querySelector('#signal-market [aria-label="监测告警与历史"]')
    expect(region).not.toBeNull()
    const alert = region!.querySelector(`[data-alert-state="${state}"]`)
    expect(alert).not.toBeNull(); expect(alert!.querySelector('strong')?.textContent).toContain(label)
    expect(alert!.textContent).toContain('主要交易所数据曾超时')
    expect(alert!.textContent).toContain('原告警观测时间')
    expect(alert!.querySelector('time')?.dateTime).toBe('2026-11-01T00:00:00Z')
    if (state === 'resolved') expect(alert!.textContent).toContain('历史')
    if (state === 'unrecognized') expect(alert!.textContent).not.toContain('已解除')
  })
})
it('告警刷新为resolved后保留历史原文和时间，不再冒充active', async () => {
  owner = 'owner'
  let reads = 0
  vi.stubGlobal('fetch', vi.fn(async input => {
    const matched = String(input).endsWith('/positioning')
    return new Response(JSON.stringify(matched ? alertSnapshot(reads++ === 0 ? 'active' : 'resolved') : {}), { status: matched ? 200 : 503 })
  }))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, async host => {
    expect(host.querySelector('[data-alert-state="active"]')).not.toBeNull()
    const refresh = Array.from(host.querySelectorAll<HTMLButtonElement>('button')).find(button => button.textContent === '刷新监测')!
    await act(async () => refresh.click())
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 70)) })
    expect(host.querySelector('[data-alert-state="active"]')).toBeNull()
    const alert = host.querySelector('[data-alert-state="resolved"]')!
    expect(alert.textContent).toContain('已解除'); expect(alert.textContent).toContain('历史')
    expect(alert.textContent).toContain('主要交易所数据曾超时')
    expect(alert.querySelector('time')?.dateTime).toBe('2026-11-01T00:00:00Z')
  })
})

it('固定摘要同屏保留已过期发表概率和最新失败，并显示当前分区未启用周期', async () => {
  owner = 'owner'
  const partition = { account_kind: 'user_declared' as const, account_id: 'declared', instrument_id: 'okx:BTC-USDT-SWAP' as const, profile_ref: 'profile' }
  saveSettingsSelection(owner, partition)
  vi.spyOn(settingsApi, 'current').mockResolvedValue(null)
  vi.spyOn(perpetualResearchSchedules, 'current').mockResolvedValue({ owner_id: owner, partition, horizon: '4h', state: 'not_enabled',
    state_version: 0, next_due_at: null, last_slot: null, missed_slots: 0, receipt: null, revision: null, schema_version: 'perpetual-research-schedule-view.v1' } as ScheduleView)
  vi.mocked(analysisRecordsApi.runs).mockResolvedValue([run('published'), run('new-failure', 'failed', '2026-11-02T00:00:00Z')])
  vi.spyOn(analysisRecordsApi, 'read').mockImplementation(async id => ({ ...record(id), owner_id: owner!, partition,
    published_at: id === 'published' ? '2026-11-01T00:30:00Z' : null, forecast_as_of: '2026-11-01T00:00:00Z',
    forecast_window_start: '2026-11-01T00:30:00Z', forecast_window_end: '2026-11-01T04:30:00Z',
    ...(id === 'new-failure' ? { final_probabilities: null, action: null, reason: null, error_code: 'provider_credits_exhausted' } : {}) }))
  await render(<ProductPages scene="home" onNavigate={vi.fn()} />, host => {
    const summary = host.querySelector('#signal-status')
    expect(summary).not.toBeNull()
    for (const text of ['40%', '已过期', '最近研究失败', '周期研究未启用', '当前额度未核验', '手填账户']) expect(summary!.textContent).toContain(text)
    expect(summary!.querySelector('a[href="#/report?run=published"]')).not.toBeNull()
    expect(summary!.querySelector('a[href="#/runs?run=new-failure"]')).not.toBeNull()
    expect(summary!.textContent).not.toContain('下次计划：2026')
  })
})
