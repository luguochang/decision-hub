import { z } from 'zod'
import { request } from './client'

const date = z.string().datetime({ offset: true })
const grade = z.enum(['S', 'A', 'B'])
const probabilities = z.object({ up: z.number().min(0).max(1), neutral: z.number().min(0).max(1), down: z.number().min(0).max(1) }).strict().refine(p => Math.abs(p.up + p.neutral + p.down - 1) < .00001)
const scenario = z.object({ scenario: z.enum(['above', 'in_line', 'below']), sample_count: z.number().int().nonnegative(), probabilities: probabilities.nullable(), action: z.string() }).strict()
const coverage = z.record(z.unknown())
const fraction = z.number().finite().min(0).max(1).nullable()
const marketContext = z.object({ as_of: date.nullable(), status: z.enum(['available', 'stale', 'unavailable']), symbol: z.literal('BTCUSDT'),
  dvol: z.number().finite().nullable(), crowding: z.object({ long: fraction, short: fraction }).strict(),
  source_url: z.string().url().nullable(), gaps: z.array(z.string()),
  feature_semantics: z.literal('positioning-live-full.v2').optional(), state: z.enum(['A', 'B', 'C', 'D', 'none', 'unknown']).optional(),
}).strict().refine(value => Boolean(value.feature_semantics) === Boolean(value.state), '完整背景的口径与状态须同时提供')
const catalog = z.object({ family: z.string(), title: z.string(), publisher: z.string(), frequency: z.string(), beijing_time: z.string(), requested_grade: grade,
  measured_grade: grade.nullable(), measured_vol_ratio: z.number().positive().nullable(), average_btc_impact: z.number().nonnegative().nullable(),
  sample_count: z.number().int().nonnegative(), source_url: z.string().url(), coverage }).strict()
const event = z.object({ event_key: z.string(), family: z.string(), title: z.string(), phase: z.string().nullable(), scheduled_at: date, known_at: date, source_url: z.string().url(),
  grade: grade.nullable(), requested_grade: grade, card_state: z.enum(['not_due', 'released', 'volatility_only', 'scenario_estimate']), due_at: date,
  consensus_value: z.union([z.number(), z.string()]).nullable(), consensus_status: z.enum(['expected_unknown', 'public_consensus']), consensus_source_url: z.string().url().nullable().optional(), consensus_known_at: date.nullable().optional(), probabilities: probabilities.nullable(), scenarios: z.array(scenario),
  volatility_context: z.object({ measured_vol_ratio: z.number().positive().nullable(), sample_count: z.number().int().nonnegative(), coverage }).strict(),
  dvol: z.number().nullable(), crowding: z.number().nullable(), market_context: marketContext.optional(), protective_guidance: z.string(), gaps: z.array(z.string()) }).strict()
export const positioningEventsSchema = z.object({ schema_version: z.literal('positioning-events.v1'), as_of: date,
  catalog: z.array(catalog), events: z.array(event), uncovered_families: z.array(z.string()) }).strict().superRefine((value, context) => {
  for (const e of value.events) {
    if (new Date(e.known_at) > new Date(value.as_of) || (e.consensus_status === 'expected_unknown'
      && (e.probabilities !== null || e.scenarios.some(s => s.probabilities !== null))))
      context.addIssue({ code: z.ZodIssueCode.custom, message: '事件包含未来信息或未经预期支持的方向概率' })
    if (e.market_context?.feature_semantics && e.market_context.as_of && new Date(e.market_context.as_of) > new Date(value.as_of))
      context.addIssue({ code: z.ZodIssueCode.custom, message: '完整市场背景不得包含查询时点之后的观测' })
  }
})
export type PositioningEvents = z.infer<typeof positioningEventsSchema>
export type PositioningEvent = PositioningEvents['events'][number]
export const positioningEventsApi = {
  read: async (signal?: AbortSignal): Promise<PositioningEvents> => positioningEventsSchema.parse(await request('/v1/decision-settings/research/positioning-events', { signal, credentials: 'same-origin' })),
}
