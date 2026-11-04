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
const timingDetail = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('approximate_local_time'), local_time: z.string().regex(/^(?:[01]\d|2[0-3]):[0-5]\d$/) }).strict(),
  z.object({ kind: z.literal('after_stage'), event_key: z.string().min(1) }).strict(),
])
const event = z.object({ event_key: z.string(), family: z.string(), title: z.string(), phase: z.string().nullable(), scheduled_at: date.nullable(), known_at: date, source_url: z.string().url(),
  time_precision: z.enum(['exact', 'date', 'window']).optional(), scheduled_date: z.string().nullable().optional(),
  scheduled_end_date: z.string().nullable().optional(), timing_detail: timingDetail.nullable().optional(),
  source_timezone: z.string().nullable().optional(), jurisdiction: z.string().nullable().optional(),
  window_start_at: date.nullable().optional(), window_end_at: date.nullable().optional(),
  grade: grade.nullable(), requested_grade: grade, card_state: z.enum(['not_due', 'released', 'volatility_only', 'scenario_estimate', 'calendar_only', 'window_open']), due_at: date.nullable(),
  consensus_value: z.union([z.number(), z.string()]).nullable(), consensus_status: z.enum(['expected_unknown', 'public_consensus']), consensus_source_url: z.string().url().nullable().optional(), consensus_known_at: date.nullable().optional(), probabilities: probabilities.nullable(), scenarios: z.array(scenario),
  volatility_context: z.object({ measured_vol_ratio: z.number().positive().nullable(), sample_count: z.number().int().nonnegative(), coverage }).strict(),
  dvol: z.number().nullable(), crowding: z.number().nullable(), market_context: marketContext.optional(), protective_guidance: z.string(), gaps: z.array(z.string()) }).strict()
const coverageAudit = z.object({ status: z.enum(['unavailable', 'incomplete', 'verified']), manifest_as_of: date.nullable(),
  review_window: z.object({ start: z.string(), end: z.string() }).strict().nullable(), missing_event_keys: z.array(z.string()),
  unregistered_families: z.array(z.string()), unreviewed_or_stale_sources: z.array(z.string()), reasons: z.array(z.string()) }).strict()
export const positioningEventsSchema = z.object({ schema_version: z.literal('positioning-events.v1'), as_of: date,
  catalog: z.array(catalog), events: z.array(event), uncovered_families: z.array(z.string()), coverage_audit: coverageAudit.optional() }).strict().superRefine((value, context) => {
  if (value.coverage_audit?.manifest_as_of && new Date(value.coverage_audit.manifest_as_of) > new Date(value.as_of))
    context.addIssue({ code: z.ZodIssueCode.custom, message: '覆盖清单不能来自查询时点之后' })
  for (const e of value.events) {
    const precision = e.time_precision ?? 'exact'
    let validZone = true
    if (e.source_timezone != null) { try { new Intl.DateTimeFormat('en', { timeZone: e.source_timezone }) } catch { validZone = false } }
    const validDay = e.scheduled_date && /^\d{4}-\d{2}-\d{2}$/.test(e.scheduled_date)
      && !Number.isNaN(Date.parse(e.scheduled_date)) && new Date(e.scheduled_date).toISOString().slice(0, 10) === e.scheduled_date
    const end = e.scheduled_end_date
    const validEnd = end == null || (/^\d{4}-\d{2}-\d{2}$/.test(end) && !Number.isNaN(Date.parse(end))
      && new Date(end).toISOString().slice(0, 10) === end && Boolean(e.scheduled_date && end >= e.scheduled_date))
    if (!validEnd || (precision !== 'date' && (end != null || e.timing_detail != null))
      || (e.timing_detail?.kind === 'approximate_local_time' && !e.source_timezone))
      context.addIssue({ code: z.ZodIssueCode.custom, message: '日期范围或近似本地时刻无效' })
    if (e.phase === 'written_commentary' || e.timing_detail?.kind === 'after_stage') {
      const detail = e.timing_detail
      const parent = detail?.kind === 'after_stage' ? value.events.find(row => row.event_key === detail.event_key) : undefined
      const keys = ['family', 'jurisdiction', 'scheduled_date', 'scheduled_end_date', 'source_timezone', 'source_url'] as const
      if (!parent || parent === e || e.phase !== 'written_commentary' || e.family !== 'mega_earnings'
        || !e.jurisdiction || parent.phase !== 'earnings_release' || precision !== 'date' || parent.time_precision !== 'date'
        || !e.source_url.startsWith('https://') || keys.some(key => (parent[key] ?? null) !== (e[key] ?? null))
        || new Date(parent.known_at) > new Date(e.known_at))
        context.addIssue({ code: z.ZodIssueCode.custom, message: '书面评论必须关联同一官方事项且已获知的业绩公开阶段' })
    }
    if (!validZone || (precision === 'exact' && (!e.scheduled_at || e.scheduled_date || e.window_start_at || e.window_end_at))
      || (precision === 'date' && (e.scheduled_at !== null || !validDay || e.window_start_at || e.window_end_at || (!e.source_timezone && !e.jurisdiction?.trim())))
      || (precision === 'window' && (e.scheduled_at !== null || e.scheduled_date || !e.window_start_at || (e.window_end_at && e.window_start_at && new Date(e.window_end_at) <= new Date(e.window_start_at)))))
      context.addIssue({ code: z.ZodIssueCode.custom, message: '事件日期精度、时区或窗口无效' })
    if (e.family === 'us_federal_election' && (e.probabilities !== null || e.scenarios.length > 0 || e.consensus_status !== 'expected_unknown'))
      context.addIssue({ code: z.ZodIssueCode.custom, message: '选举尚无适配条件模型，方向概率必须未知' })
    if (e.gaps.includes('phase_measurement_unavailable') && (e.grade !== null || e.volatility_context.sample_count !== 0
      || e.probabilities !== null || e.scenarios.length > 0 || e.consensus_status !== 'expected_unknown'))
      context.addIssue({ code: z.ZodIssueCode.custom, message: '未测阶段不得继承同族测量或方向估计' })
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
