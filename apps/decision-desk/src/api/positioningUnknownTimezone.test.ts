import { expect, it } from 'vitest'
import { positioningEventsSchema } from './positioningEvents'

const event = { event_key: 'ecb:date', family: 'ecb', title: '欧洲央行官方日期', phase: 'policy_meeting',
  scheduled_at: null, scheduled_date: '2026-12-17', scheduled_end_date: '2026-12-18', time_precision: 'date',
  source_timezone: null, jurisdiction: 'EA', window_start_at: null, window_end_at: null, timing_detail: null,
  known_at: '2026-11-05T00:00:00Z', source_url: 'https://www.ecb.europa.eu/', grade: null, requested_grade: 'A',
  card_state: 'calendar_only', due_at: null, consensus_value: null, consensus_status: 'expected_unknown',
  probabilities: null, scenarios: [], volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} },
  dvol: null, crowding: null, protective_guidance: '方向概率未知', gaps: ['phase_measurement_unavailable'] }
const response = (change: Record<string, unknown> = {}) => ({ schema_version: 'positioning-events.v1', as_of: event.known_at,
  catalog: [], events: [{ ...event, ...change }], uncovered_families: [] })
it('真实EA官方日期保留未知时区，不伪US或柏林精确时刻', () => {
  const value = positioningEventsSchema.parse(response())
  expect(value.events[0].jurisdiction).toBe('EA')
  expect(value.events[0].source_timezone).toBeNull()
  expect(value.events[0].scheduled_at).toBeNull()
})
it.each([null, '', '   '])('未知时区而辖区为%s时仍拒绝', jurisdiction => {
  expect(positioningEventsSchema.safeParse(response({ jurisdiction })).success).toBe(false)
})
it('新日期支持不放宽约数必须有来源时区、时区字符串与exact精度门', () => {
  expect(positioningEventsSchema.safeParse(response({ timing_detail: { kind: 'approximate_local_time', local_time: '13:20' } })).success).toBe(false)
  expect(positioningEventsSchema.safeParse(response({ source_timezone: '' })).success).toBe(false)
  expect(positioningEventsSchema.safeParse(response({ time_precision: 'exact', scheduled_at: '2026-12-17T13:15:00Z' })).success).toBe(false)
})
