import { expect, it } from 'vitest'
import { positioningEventsSchema } from './positioningEvents'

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
