import { expect, it } from 'vitest'
import { positioningEventsSchema } from './positioningEvents'

const at = '2026-11-05T00:00:00Z'
const card = { event_key: 'nvda:release', family: 'mega_earnings', title: 'NVDA业绩公开', phase: 'earnings_release',
  scheduled_at: null, scheduled_date: '2026-11-17', scheduled_end_date: null, time_precision: 'date',
  source_timezone: 'America/Los_Angeles', jurisdiction: 'US-NVDA', window_start_at: null, window_end_at: null,
  timing_detail: { kind: 'approximate_local_time', local_time: '13:20' }, known_at: at,
  source_url: 'https://investor.nvidia.com/', grade: null, requested_grade: 'A', card_state: 'calendar_only', due_at: null,
  consensus_value: null, consensus_status: 'expected_unknown', probabilities: null, scenarios: [],
  volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} }, dvol: null, crowding: null,
  protective_guidance: '约数非精确时刻；方向未知', gaps: ['phase_measurement_unavailable'] }
const response = (changes: Record<string, unknown> = {}) => ({ schema_version: 'positioning-events.v1', as_of: at,
  events: [{ ...card, ...changes }], catalog: [], uncovered_families: [] })
it('新阶段API保留近似本地钟点、无精确scheduled_at', () => {
  const value = positioningEventsSchema.safeParse(response())
  expect(value.success).toBe(true)
})
it('BOJ日期范围含末日，与单独发布会区分', () => {
  expect(positioningEventsSchema.safeParse(response({ event_key: 'boj:meeting', family: 'boj', phase: 'policy_meeting',
    scheduled_date: '2026-12-17', scheduled_end_date: '2026-12-18', timing_detail: null,
    source_timezone: 'Asia/Tokyo', jurisdiction: 'JP' })).success).toBe(true)
})
it('拒绝空末日而不是将其当作省略字段', () => {
  expect(positioningEventsSchema.safeParse(response({ scheduled_end_date: '' })).success).toBe(false)
})
it('评论仅保留after_stage关系，不复制公开业绩约数为精确时刻', () => {
  const release = { ...card }
  const comment = { ...card, event_key: 'nvda:comment', phase: 'written_commentary',
    timing_detail: { kind: 'after_stage', event_key: release.event_key } }
  expect(positioningEventsSchema.safeParse({ ...response(), events: [release, comment] }).success).toBe(true)
})
it.each([{ phase: 'earnings_call' }, { jurisdiction: 'US-OTHER' }, { family: 'boj' },
  { scheduled_date: '2026-11-18' }, { source_timezone: 'America/New_York' },
  { source_url: 'https://example.com/another' }, { known_at: '2026-11-04T23:30:00Z' }])('拒绝跨事项/电话会/较晚获知的错误评论引用 %j', change => {
  const release = { ...card, known_at: '2026-11-04T22:00:00Z', ...change }
  const comment = { ...card, known_at: '2026-11-04T23:00:00Z', event_key: 'nvda:comment', phase: 'written_commentary',
    timing_detail: { kind: 'after_stage', event_key: release.event_key } }
  expect(positioningEventsSchema.safeParse({ ...response(), events: [release, comment] }).success).toBe(false)
})
