import { expect, it } from 'vitest'
import { positioningEventsSchema } from './positioningEvents'

it('接受全国日期与开放观察窗口，拒绝伪造精确时刻和选举方向概率', () => {
  const at = '2026-11-05T00:00:00Z'
  const event = { event_key: 'election:US', family: 'us_federal_election', title: '美国联邦选举', phase: 'voting',
    scheduled_at: null, scheduled_date: '2026-11-03', time_precision: 'date', source_timezone: null, jurisdiction: 'US',
    window_start_at: null, window_end_at: null, known_at: at, source_url: 'https://www.fec.gov/', grade: null, requested_grade: 'S',
    card_state: 'calendar_only', due_at: null, consensus_value: null, consensus_status: 'expected_unknown', probabilities: null,
    scenarios: [], volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null,
    protective_guidance: '机制假设；方向概率未知', gaps: [] }
  const response = (change: Record<string, unknown> = {}) => ({ schema_version: 'positioning-events.v1', as_of: at,
    catalog: [], uncovered_families: [], events: [{ ...event, ...change }] })
  expect(positioningEventsSchema.safeParse(response()).success).toBe(true)
  expect(positioningEventsSchema.safeParse(response({ time_precision: 'window', scheduled_date: null, phase: 'count_reporting',
    source_timezone: 'America/New_York', jurisdiction: 'US-VA', window_start_at: '2026-11-04T00:00:00Z', card_state: 'window_open' })).success).toBe(true)
  for (const change of [{ scheduled_at: at }, { source_timezone: 'Invalid/Zone' }, { scheduled_date: '2026-02-30' },
    { probabilities: { up: .5, neutral: .2, down: .3 } }, { consensus_status: 'public_consensus', consensus_value: 2,
      scenarios: [{ scenario: 'above', sample_count: 12, probabilities: { up: .5, neutral: .2, down: .3 }, action: '未知' }] }])
    expect(positioningEventsSchema.safeParse(response(change)).success).toBe(false)
})

it('validates a separate generic event response and rejects false directions without consensus', () => {
  const at = '2026-11-01T12:00:00Z'
  const card = { event_key: 'pce:fixture', family: 'pce', title: '美国 PCE 与个人收支',
    phase: null, scheduled_at: '2026-11-02T12:00:00Z', known_at: at,
    source_url: 'https://www.bea.gov/news/schedule', grade: null, requested_grade: 'S',
    card_state: 'volatility_only', due_at: '2026-10-30T12:00:00Z', consensus_value: null,
    consensus_status: 'expected_unknown', probabilities: null, scenarios: [
      { scenario: 'above', probabilities: null, sample_count: 0, action: '控制仓位' },
      { scenario: 'in_line', probabilities: null, sample_count: 0, action: '控制仓位' },
      { scenario: 'below', probabilities: null, sample_count: 0, action: '控制仓位' }],
    volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} },
    dvol: null, crowding: null, protective_guidance: '控制仓位', gaps: ['expected_unknown'] }
  const result = { schema_version: 'positioning-events.v1', as_of: at, catalog: [], events: [card], uncovered_families: ['cpi'] }
  expect(positioningEventsSchema.parse(result).events[0].title).toContain('PCE')
  expect(positioningEventsSchema.safeParse({ ...result, events: [{ ...card, probabilities: { up: .6, neutral: .2, down: .2 } }] }).success).toBe(false)
  expect(positioningEventsSchema.safeParse({ ...result, events: [{ ...card, known_at: '2026-11-02T12:00:00Z' }] }).success).toBe(false)
})

it('接受可选当前监测背景，拒绝非有限DVOL和越界拥挤度，旧字段不变', () => {
  const at = '2026-11-01T12:00:00Z'
  const context = { as_of: at, status: 'available', symbol: 'BTCUSDT', dvol: 42.5,
    crowding: { long: 0.9, short: 0.8 }, source_url: 'https://www.deribit.com/', gaps: [] }
  const event = { event_key: 'pce:test', family: 'pce', title: '美国PCE', phase: null, scheduled_at: '2026-11-02T12:00:00Z', known_at: at,
    source_url: 'https://www.bea.gov/news/schedule', grade: null, requested_grade: 'S', card_state: 'volatility_only', due_at: '2026-10-30T12:00:00Z',
    consensus_value: null, consensus_status: 'expected_unknown', probabilities: null, scenarios: [],
    volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null, protective_guidance: '控制仓位', gaps: [] }
  const response = (market_context?: unknown) => ({ schema_version: 'positioning-events.v1', as_of: at, catalog: [], uncovered_families: [],
    events: [{ ...event, ...(market_context === undefined ? {} : { market_context }) }] })
  expect(positioningEventsSchema.safeParse(response()).success).toBe(true)
  expect(positioningEventsSchema.safeParse(response(context)).success).toBe(true)
  for (const change of [{ dvol: Infinity }, { crowding: { long: 1.1, short: 0.8 } }, { symbol: 'ETHUSDT' }, { status: 'fresh' }]) {
    expect(positioningEventsSchema.safeParse(response({ ...context, ...change })).success).toBe(false)
  }
  expect(positioningEventsSchema.safeParse(response({ ...context, as_of: null, status: 'unavailable', dvol: null,
    crowding: { long: null, short: null }, source_url: null })).success).toBe(true)
})
