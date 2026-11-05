// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { PositioningEventCards } from './PositioningEventCards'

vi.mock('../api/positioningEvents', () => ({ positioningEventsApi: { read: vi.fn() } }))
beforeEach(() => vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: 'fixture-owner', csrf_token: 'fixture', expires_at: '2099-01-01T00:00:00Z' }))
afterEach(() => vi.restoreAllMocks())
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

it('shows the family title and protective unknown state for non-CPI cards', async () => {
  vi.mocked(positioningEventsApi.read).mockResolvedValue({ schema_version: 'positioning-events.v1',
    as_of: '2026-11-01T12:00:00Z', catalog: [], uncovered_families: ['cpi'], events: [
      { event_key: 'pce:fixture', family: 'pce', title: '美国 PCE 与个人收支', phase: null,
        scheduled_at: '2026-11-02T12:00:00Z', known_at: '2026-11-01T12:00:00Z', source_url: 'https://www.bea.gov/news/schedule',
        grade: null, requested_grade: 'S', card_state: 'volatility_only', due_at: '2026-10-30T12:00:00Z',
        consensus_value: null, consensus_status: 'expected_unknown', probabilities: null,
        scenarios: [], volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} },
        dvol: null, crowding: null, protective_guidance: '等待实际值与价格确认', gaps: ['expected_unknown'] }] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.createElement('div'), root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(r => setTimeout(r, 20)) })
    expect(host.textContent).toContain('美国 PCE 与个人收支')
    expect(host.textContent).toContain('预期未知')
    expect(host.textContent).toContain('等待实际值与价格确认')
    expect(host.querySelectorAll('table[aria-label="CPI 事前联合情景概率"]')).toHaveLength(0)
  } finally { await act(async () => root.unmount()); client.clear() }
})

const at = '2026-11-01T12:00:00Z'
const card = (id: string, state: PositioningEvent['card_state'] = 'volatility_only'): PositioningEvent => ({
  event_key: id, family: 'pce', title: `事件${id}`, phase: null, scheduled_at: state === 'not_due' ? '2026-11-12T12:00:00Z' : '2026-11-02T12:00:00Z',
  known_at: at, source_url: 'https://www.bea.gov/news/schedule', grade: null, requested_grade: 'S', card_state: state,
  due_at: '2026-10-30T12:00:00Z', consensus_value: null, consensus_status: 'expected_unknown', probabilities: null,
  scenarios: [], volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null,
  protective_guidance: '等待实际值与价格确认', gaps: [],
})
async function renderEvents(events: PositioningEvent[], verify: (host: HTMLDivElement) => void) {
  vi.mocked(positioningEventsApi.read).mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: at,
    events, catalog: [], uncovered_families: ['cpi'] } satisfies PositioningEvents)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  const host = document.createElement('div'), root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) }); verify(host)
  } finally { await act(async () => root.unmount()); client.clear() }
}
it('72小时内5张卡固定展开，59项远期保留在关闭的日程details且缺口计数常显', async () => {
  const events = [...Array.from({ length: 5 }, (_, i) => card(`near-${i}`)), ...Array.from({ length: 59 }, (_, i) => card(`far-${i}`, 'not_due'))]
  events[5].gaps = ['forecast_generation_failed']
  await renderEvents(events, host => {
    expect(host.querySelectorAll('[data-event-window="72h"] article')).toHaveLength(5)
    const future = host.querySelector<HTMLDetailsElement>('[data-event-window="future"]')
    expect(future).not.toBeNull(); expect(future!.open).toBe(false)
    expect(future!.querySelector('summary')?.textContent).toContain('59项')
    expect(future!.querySelectorAll('article')).toHaveLength(59)
    expect(host.querySelectorAll('article')).toHaveLength(64)
    expect(host.querySelector('[data-event-coverage-summary]')?.textContent).toContain('1项')
    expect(host.textContent).toContain('forecast_generation_failed')
    expect(host.textContent).toContain('日程覆盖缺口')
  })
})
it('事件卡展示当前BTC的DVOL和独立多空分位，并区分当前背景与冻结预测', async () => {
  const event = { ...card('context'), market_context: { as_of: at, status: 'available' as const, symbol: 'BTCUSDT' as const, dvol: 42.5,
    crowding: { long: 0.9, short: 0.8 }, source_url: 'https://www.deribit.com/', gaps: [] } }
  await renderEvents([event], host => {
    const context = host.querySelector('[data-event-market-context]')!
    expect(context).not.toBeNull()
    for (const text of ['当前BTC', '非事件冻结预测', '42.5', '多头拥挤度分位', '90%', '空头拥挤度分位', '80%', '监测时间']) expect(context.textContent).toContain(text)
    expect(context.querySelector('time')?.dateTime).toBe(at)
  })
})
it('当前背景缺失或陈旧不补零，旧响应的nullable字段仍可查看', async () => {
  const missing = { ...card('missing'), market_context: { as_of: null, status: 'unavailable' as const, symbol: 'BTCUSDT' as const,
    dvol: null, crowding: { long: null, short: null }, source_url: null, gaps: ['positioning_snapshot_missing'] } }
  const stale = { ...card('stale'), market_context: { ...missing.market_context, as_of: at, status: 'stale' as const, dvol: 35.5 } }
  const legacy = { ...card('legacy'), dvol: 41, crowding: 0.5 }
  await renderEvents([missing, stale, legacy], host => {
    const contexts = host.querySelectorAll('[data-event-market-context]')
    expect(contexts).toHaveLength(3)
    expect(contexts[0].textContent).toContain('未知'); expect(contexts[0].textContent).not.toContain('0%')
    expect(contexts[1].textContent).toContain('已陈旧'); expect(contexts[1].textContent).toContain('35.5')
    expect(contexts[2].textContent).toContain('旧版DVOL'); expect(contexts[2].textContent).toContain('41')
    expect(contexts[2].textContent).toContain('综合拥挤度'); expect(contexts[2].textContent).toContain('0.5')
  })
})

it('投票日期和开放计票窗口可见，未知概率与名单外覆盖缺项固定展示', async () => {
  const date = { ...card('election'), family: 'us_federal_election', title: '美国联邦选举', phase: 'voting',
    scheduled_at: null, due_at: null, scheduled_date: '2026-11-03', time_precision: 'date' as const,
    source_timezone: null, jurisdiction: 'US', card_state: 'calendar_only' as const,
    protective_guidance: '机制假设；方向概率未知', scenarios: [] }
  const window = { ...date, event_key: 'count:VA', phase: 'count_reporting', time_precision: 'window' as const,
    scheduled_date: null, source_timezone: 'America/New_York', jurisdiction: 'US-VA',
    window_start_at: '2026-11-04T00:00:00Z', window_end_at: null, card_state: 'window_open' as const }
  vi.mocked(positioningEventsApi.read).mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: at,
    events: [date, window], catalog: [], uncovered_families: [], coverage_audit: { status: 'incomplete', manifest_as_of: at,
      review_window: { start: '2026-11-01', end: '2026-12-31' }, missing_event_keys: ['outside:major'],
      unregistered_families: ['outside_family'], unreviewed_or_stale_sources: ['macro'], reasons: [] } })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  const host = document.createElement('div'), root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
    expect(host.textContent).toContain('美国各地当地日期')
    expect(host.textContent).toContain('无统一北京时间')
    expect(host.textContent).toContain('结束未知')
    expect(host.textContent).toContain('方向概率未知')
    const audit = host.querySelector('[data-independent-event-coverage]')!
    expect(audit.textContent).toContain('outside:major')
    expect(audit.textContent).toContain('outside_family')
    expect(audit.closest('details')).toBeNull()
    expect(host.querySelectorAll('article')).toHaveLength(2)
  } finally { await act(async () => root.unmount()); client.clear() }
})

async function renderCoverage(audit: PositioningEvents['coverage_audit'], verify: (host: HTMLDivElement) => void, catalog: PositioningEvents['catalog'] = []) {
  vi.mocked(positioningEventsApi.read).mockResolvedValue({ schema_version: 'positioning-events.v1', as_of: at,
    events: [], catalog, uncovered_families: [], ...(audit ? { coverage_audit: audit } : {}) })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  const host = document.createElement('div'), root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) }); verify(host)
  } finally { await act(async () => root.unmount()); client.clear() }
}
const coverage = (reasons: string[], status: 'incomplete' | 'verified' = 'incomplete'): NonNullable<PositioningEvents['coverage_audit']> => ({
  status, manifest_as_of: at, review_window: { start: '2026-11-01', end: '2026-12-31' },
  missing_event_keys: [], unregistered_families: [], unreviewed_or_stale_sources: [], reasons,
})
const coverageOutsideDetails = (audit: Element) => {
  const visible = audit.cloneNode(true) as Element
  visible.querySelectorAll('details').forEach(detail => detail.remove())
  return visible.textContent
}

it('决议阶段来源未确认时常显中文限制，并将原始缺口编号保留在关闭的详情中', async () => {
  const reason = 'coverage_source_requirement_unresolved:official-stage-unverified:fomc:2026-12-09:announcement'
  await renderCoverage(coverage([reason]), host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    const visible = coverageOutsideDetails(audit)
    for (const text of ['尚未完成', 'FOMC', '决议', '尚未独立确认', '会议日期', '新闻发布会']) expect(visible).toContain(text)
    expect(visible).not.toContain(reason)
    const detail = audit.querySelector('details')!
    expect(detail).not.toBeNull(); expect(detail.open).toBe(false)
    expect(detail.textContent).toContain(reason)
    expect(audit.querySelector('time')).toBeNull()
    expect(audit.textContent).not.toContain('%')
  })
})

it('其他来源缺口和未来才知的材料使用通用中文计数，不投射FOMC阶段或具体时刻', async () => {
  const reasons = ['coverage_source_requirement_unresolved:unknown-source:release',
    'coverage_source_requirement_not_known_at_cutoff', 'coverage_source_requirement_invalid']
  await renderCoverage(coverage(reasons), host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    const visible = coverageOutsideDetails(audit)
    expect(visible).toContain('3条来源核验提示')
    expect(visible).toContain('来源事项尚未确认')
    expect(visible).not.toContain('FOMC')
    for (const reason of reasons) {
      expect(visible).not.toContain(reason)
      expect(audit.querySelector('details')?.textContent).toContain(reason)
    }
    expect(audit.querySelector('time')).toBeNull()
    expect(audit.textContent).not.toContain('%')
  })
})

it('旧覆盖响应和旧限制原因保持兼容，缺失审计仍显示未知限制', async () => {
  await renderCoverage(coverage([], 'verified'), host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    expect(audit.textContent).toContain('已核对清单范围')
    expect(audit.textContent).toContain('仅覆盖已核对清单范围')
    expect(audit.querySelector('details')).toBeNull()
  })
  await renderCoverage(coverage(['coverage_requirement_not_known_at_cutoff:legacy:event']), host => {
    expect(coverageOutsideDetails(host.querySelector('[data-independent-event-coverage]')!))
      .toContain('coverage_requirement_not_known_at_cutoff:legacy:event')
  })
  await renderCoverage(undefined, host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    expect(audit.textContent).toContain('尚未完成')
    expect(audit.textContent).toContain('独立必查清单不可用')
  })
})

it('必查日程核对不一致同时说明可能缺失日程或日期、阶段未匹配', async () => {
  await renderCoverage({ ...coverage([]), missing_event_keys: ['identity:date-or-phase'] }, host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    expect(coverageOutsideDetails(audit)).toContain('日程缺失或日期、阶段核对不一致：1项')
    expect(audit.querySelector('details')?.textContent).toContain('identity:date-or-phase')
  })
})

const catalogFamily = (family: string, title: string): PositioningEvents['catalog'][number] => ({
  family, title, publisher: '官方来源', frequency: '按日程', beijing_time: '尚未核实', requested_grade: 'S',
  measured_grade: null, measured_vol_ratio: null, average_btc_impact: null, sample_count: 0,
  source_url: 'https://example.org/calendar', coverage: {},
})
const rawDetail = (audit: Element, title: string) => [...audit.querySelectorAll('details')]
  .find(detail => detail.querySelector('summary')?.textContent === title)

it('17条日程缺失或不一致默认显示目录中文类别和数量，所有原码完整保留在关闭详情', async () => {
  const keys = [...Array.from({ length: 12 }, (_, i) => `cpi:fixture-${i}`),
    ...Array.from({ length: 3 }, (_, i) => `fomc:fixture-${i}`), 'outside:unknown', 'unrecognized']
  const catalog = [catalogFamily('cpi', '美国 CPI'), catalogFamily('fomc', '美联储 FOMC 决议与发布会')]
  await renderCoverage({ ...coverage([]), missing_event_keys: keys }, host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    const visible = coverageOutsideDetails(audit)
    for (const text of ['日程缺失或日期、阶段核对不一致：17项', '美国 CPI12项',
      '美联储 FOMC 决议与发布会3项', '其他待核对事项2项']) expect(visible).toContain(text)
    const detail = rawDetail(audit, '日程核对缺口原码')!
    expect(detail).toBeDefined(); expect(detail.open).toBe(false)
    expect(detail.querySelectorAll('li')).toHaveLength(17)
    for (const key of keys) { expect(visible).not.toContain(key); expect(detail.textContent).toContain(key) }
    expect(audit.querySelector('time')).toBeNull()
    expect(audit.textContent).not.toContain('%')
  }, catalog)
})

it('未知编号和相似前缀不会猜测事件族，待核对事项数量与全部原码保持一致', async () => {
  const keys = ['unknown:one', 'another', 'cpi_extra:two', 'cpi']
  await renderCoverage({ ...coverage([]), missing_event_keys: keys }, host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    const visible = coverageOutsideDetails(audit)
    expect(visible).toContain('日程缺失或日期、阶段核对不一致：4项（其他待核对事项4项）')
    expect(visible).not.toContain('美国 CPI')
    const detail = rawDetail(audit, '日程核对缺口原码')!
    expect(detail.querySelectorAll('li')).toHaveLength(4)
    for (const key of keys) expect(detail.textContent).toContain(key)
  }, [catalogFamily('cpi', '美国 CPI')])
})

it('四类来源域显示中文，未知来源按实际条数提示且全部来源原码保留在关闭详情', async () => {
  const domains = ['macro_monetary', 'fiscal', 'major_earnings', 'crypto_structure', 'unknown_domain', 'another_domain']
  await renderCoverage({ ...coverage([]), unreviewed_or_stale_sources: domains }, host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    const visible = coverageOutsideDetails(audit)
    for (const text of ['未检查或已过期来源：6项', '宏观与货币政策', '财政与国债融资',
      '重要公司财报', '加密市场结构', '其他待核对来源2项']) expect(visible).toContain(text)
    const detail = rawDetail(audit, '来源域核对原码')!
    expect(detail).toBeDefined(); expect(detail.open).toBe(false)
    expect(detail.querySelectorAll('li')).toHaveLength(6)
    for (const domain of domains) { expect(visible).not.toContain(domain); expect(detail.textContent).toContain(domain) }
    expect(audit.querySelector('time')).toBeNull()
  })
})

it('未知来源编号即使与内置名称相同也使用通用提示并保留实际数量', async () => {
  const domains = ['constructor', 'toString', '__proto__']
  await renderCoverage({ ...coverage([]), unreviewed_or_stale_sources: domains }, host => {
    const audit = host.querySelector('[data-independent-event-coverage]')!
    expect(coverageOutsideDetails(audit)).toContain('未检查或已过期来源：3项（其他待核对来源3项）')
    const detail = rawDetail(audit, '来源域核对原码')!
    expect(detail.querySelectorAll('li')).toHaveLength(3)
    for (const domain of domains) expect(detail.textContent).toContain(domain)
  })
})

it.each([
  ['official_release_date', '官方发布日'],
  ['preliminary', '初值'],
  ['final', '终值'],
])('阶段与计划：%s 在卡片标题中显示中文', async (phase, label) => {
  await renderEvents([{ ...card('phase-label'), title: '阶段展示', phase }], host => {
    const heading = host.querySelector('article h3')!
    expect(heading.textContent).toBe(`阶段展示 · ${label}`)
    expect(heading.textContent).not.toContain(phase)
  })
})

it('阶段与计划：远期规则推导的声明计划常显中文说明，未带精确标记的旧卡保持原样', async () => {
  const note = '按常规会议声明发布时间规则推导的计划；实际公布时间与结果尚未核验。'
  const planned = { ...card('planned', 'not_due'), family: 'fomc', phase: 'announcement',
    scheduled_at: '2026-12-09T19:00:00Z', gaps: ['planned_statement_rule_derived'],
    protective_guidance: '应保持隐藏的远期通用保护指引' }
  const unmarked = { ...planned, event_key: 'unmarked', gaps: [] }
  const similar = { ...planned, event_key: 'similar', gaps: ['planned_statement_rule_derived_extra'] }
  await renderEvents([planned, unmarked, similar], host => {
    const future = host.querySelector<HTMLDetailsElement>('[data-event-window="future"]')!
    expect(future.open).toBe(false)
    const articles = future.querySelectorAll('article')
    expect(articles).toHaveLength(3)
    expect(coverageOutsideDetails(articles[0])).toContain(note)
    expect(coverageOutsideDetails(articles[0])).not.toContain('planned_statement_rule_derived')
    expect(articles[0].querySelector('details')?.textContent).toContain('planned_statement_rule_derived')
    expect(coverageOutsideDetails(articles[1])).not.toContain(note)
    expect(coverageOutsideDetails(articles[2])).not.toContain(note)
    for (const article of articles) {
      expect(article.textContent).not.toContain(planned.protective_guidance)
      expect(article.textContent).toContain('预期未知')
      expect(article.textContent).not.toContain('%')
    }
  })
})


it.each([
  ['release', '发布'], ['economic_projections', '经济预测摘要（含点阵图）'],
  ['minutes', '会议纪要'], ['summary_of_opinions', '意见摘要'],
  ['outlook_full_text', '完整经济展望'],
])('新增来源阶段 %s 显示中文标题', async (phase, label) => {
  await renderEvents([{ ...card('new-phase'), title: '来源事件', phase }], host => {
    expect(host.querySelector('article h3')?.textContent).toBe(`来源事件 · ${label}`)
  })
})

it('按公开规则推导的远期发布计划常显说明且只匹配完整缺口码', async () => {
  const note = '按官方公开规则推导的发布计划；实际公布时间与结果尚未核验。'
  const planned = { ...card('release-plan', 'not_due'), phase: 'release',
    gaps: ['planned_release_rule_derived'] }
  await renderEvents([planned, { ...planned, event_key: 'unmarked', gaps: [] },
    { ...planned, event_key: 'similar', gaps: ['planned_release_rule_derived_extra'] }], host => {
    const articles = host.querySelectorAll('article')
    expect(coverageOutsideDetails(articles[0])).toContain(note)
    expect(coverageOutsideDetails(articles[0])).not.toContain('planned_release_rule_derived')
    expect(articles[0].querySelector('details')?.textContent).toContain('planned_release_rule_derived')
    expect(coverageOutsideDetails(articles[1])).not.toContain(note)
    expect(coverageOutsideDetails(articles[2])).not.toContain(note)
  })
})

it('无约数时间的公司业绩公开阶段不暗示存在近似公布时刻', async () => {
  const plain = { ...card('apple'), family: 'mega_earnings', title: '苹果（AAPL）财报',
    phase: 'earnings_release', time_precision: 'date' as const, scheduled_at: null,
    scheduled_date: '2026-11-17', source_timezone: 'America/Los_Angeles' }
  await renderEvents([plain, { ...plain, event_key: 'approximate', title: '英伟达（NVDA）财报',
    timing_detail: { kind: 'approximate_local_time', local_time: '13:20' } }], host => {
    const headings = [...host.querySelectorAll('article h3')].map(heading => heading.textContent)
    expect(headings).toContain('苹果（AAPL）财报 · 业绩公开')
    expect(headings).toContain('英伟达（NVDA）财报 · 业绩公开（约数时刻）')
  })
})

it('来源公司标题可直接搜索且不会显示同族其他公司', async () => {
  const apple = { ...card('apple-search'), family: 'mega_earnings', title: '苹果（AAPL）财报' }
  vi.mocked(positioningEventsApi.read).mockResolvedValue({ schema_version: 'positioning-events.v1',
    as_of: at, events: [apple, { ...apple, event_key: 'amazon-search', title: '亚马逊（AMZN）财报' }],
    catalog: [], uncovered_families: [] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  const host = document.createElement('div'), root = createRoot(host)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><PositioningEventCards search="AAPL" /></QueryClientProvider>))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) })
    expect(host.querySelectorAll('article')).toHaveLength(1)
    expect(host.querySelector('article h3')?.textContent).toBe('苹果（AAPL）财报')
  } finally { await act(async () => root.unmount()); client.clear() }
})
