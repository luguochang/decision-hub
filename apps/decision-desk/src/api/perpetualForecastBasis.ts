import { z } from 'zod'
import { decisionHorizonV2Schema, decisionSourceRefV1Schema } from '../../../../packages/contracts_ts/src/generated/r2'
import { canonicalDecisionBody as canonical, decisionBodyHash as hash } from './decisionOriginals'
import type { PerpetualAdviceView } from './perpetualAdvice'

const decimal = z.string().regex(/^-?(?:0|[1-9]\d*)(?:\.\d+)?$/)
const probabilities = z.array(z.object({ outcome_id: z.enum(['up', 'neutral', 'down']), value: decimal }).strict()).length(3)
export const positioningProbabilitiesSchema = z.object({ up: z.number().finite().min(0).max(1), neutral: z.number().finite().min(0).max(1), down: z.number().finite().min(0).max(1) }).strict()
  .refine(value => Math.abs(value.up + value.neutral + value.down - 1) <= 1e-6, '方向概率合计须为1')
const fraction = z.number().finite().min(0).max(1).nullable()
export const positioningTailSchema = z.object({ up_3pct: fraction, down_3pct: fraction, up_5pct: fraction, down_5pct: fraction }).strict()
export const positioningCrowdingSchema = z.object({ long: fraction, short: fraction }).strict()
const sourceDate = z.string().datetime({ offset: true })
const sha256 = z.string().regex(/^[a-f0-9]{64}$/)
const finite = z.number().finite().nullable()
const venueFunding = z.object({ reference_count: z.number().int().nonnegative(), mean: finite, std: finite, z: finite,
  current_rate: finite, previous_rate: finite, cadence_seconds: z.number().int().positive().nullable(),
  coverage_start: sourceDate.nullable(), coverage_end: sourceDate.nullable(), current_settlement_at: sourceDate.nullable(),
  previous_settlement_at: sourceDate.nullable() }).strict()
const fundingFull = z.object({ schema_version: z.literal('positioning-funding.v2'), as_of: sourceDate,
  f3: finite, f3_percentile: fraction, funding: finite, funding_previous_24h: finite,
  paired_reference_count: z.number().int().nonnegative(), per_venue: z.object({ binance: venueFunding, okx: venueFunding }).strict(),
  missing: z.array(z.string()), semantics: z.literal('current_indicative_vs_realized_history') }).strict()
const liquidationRisk = z.object({ liquidation_complete: z.boolean(), liquidation_reference_hours: z.number().int().nonnegative(),
  liquidation_long_1h: z.number().finite().nonnegative().nullable(), liquidation_short_1h: z.number().finite().nonnegative().nullable(),
  liquidation_percentile99: z.number().finite().positive().nullable() }).strict()
const liquidationReference = z.object({ schema_version: z.literal('positioning-liquidation.v1'), symbol: z.enum(['BTCUSDT', 'ETHUSDT']),
  as_of: sourceDate, status: z.enum(['ready', 'unknown']), observed_hours: z.number().int().nonnegative(),
  partial_hours: z.number().int().nonnegative(), gap_hours: z.number().int().nonnegative(), reference_hours: z.number().int().nonnegative(),
  reference_sha256: sha256, state_sha256: sha256.nullable(), observation_sha256: sha256, observation_ref: z.string().min(1) }).strict()
const liquidationEvidence = z.object({ symbol: z.enum(['BTCUSDT', 'ETHUSDT']), window_start: sourceDate, window_end: sourceDate,
  known_at: sourceDate, percentile99: z.number().finite().positive(), value: z.number().finite().nonnegative(),
  reference_hours: z.number().int().min(168), reference: liquidationReference, risk: liquidationRisk,
  kind: z.enum(['current', 'historical']), evaluation_id: z.string().min(1).optional() }).strict()
const liquidationConfirmation = z.object({ truth: z.enum(['true', 'unknown']), evidence: liquidationEvidence.nullable(),
  reasons: z.array(z.string()) }).strict().refine(value => (value.truth === 'true') === (value.evidence !== null), '清算真值与原件须一致')
const truth = z.enum(['true', 'false', 'unknown'])
export const positioningFullObservationSchema = z.object({ schema_version: z.literal('positioning-full-features.v2'),
  feature_semantics: z.literal('positioning-live-full.v2'), as_of: sourceDate,
  values: z.record(z.union([z.number().finite(), z.string(), z.null()])), crowding: positioningCrowdingSchema,
  state: z.enum(['A', 'B', 'C', 'D', 'none', 'unknown']), state_conditions: z.object({ A: truth, B: truth, C: truth, D: truth }).strict(),
  missing: z.array(z.string()), funding: fundingFull, liquidation_confirmation: liquidationConfirmation, reasons: z.record(z.string()),
  config_sha256: sha256, input_ref: z.string().min(1), input_sha256: sha256,
}).strict().superRefine((value, context) => {
  if (Date.parse(value.as_of) !== Date.parse(value.funding.as_of)) context.addIssue({ code: 'custom', message: '双源特征时点须一致' })
  for (const key of ['f3', 'f3_percentile', 'funding', 'funding_previous_24h'] as const) {
    if (value.values[key] !== value.funding[key]) context.addIssue({ code: 'custom', message: '资金费字段与计算原件不一致', path: ['values', key] })
  }
  for (const [venue, source] of Object.entries(value.funding.per_venue)) {
    const start = source.coverage_start, end = source.coverage_end
    if ((start === null) !== (end === null) || (start && end && Date.parse(start) > Date.parse(end))
      || [start, end, source.previous_settlement_at].some(at => at !== null && Date.parse(at) > Date.parse(value.as_of))) {
      context.addIssue({ code: 'custom', message: '历史资金费覆盖须有序且在决策时点之前', path: ['funding', 'per_venue', venue] })
    }
  }
  const evidence = value.liquidation_confirmation.evidence
  if (evidence && (Date.parse(evidence.known_at) > Date.parse(value.as_of) || Date.parse(evidence.window_end) > Date.parse(value.as_of)
    || Date.parse(evidence.reference.as_of) > Date.parse(value.as_of)
    || Date.parse(evidence.window_start) < Date.parse(value.as_of) - 86400000
    || Date.parse(evidence.window_end) - Date.parse(evidence.window_start) !== 3600000)) {
    context.addIssue({ code: 'custom', message: '清算确认须在同期24小时内且已公开' })
  }
})
export type PositioningFullObservation = z.infer<typeof positioningFullObservationSchema>
const positioningLegacySchema = z.object({ status: z.enum(['qualified', 'not_qualified', 'unavailable']), model_version: z.string().nullable(),
  probabilities: positioningProbabilitiesSchema.nullable(), reference_probabilities: positioningProbabilitiesSchema.nullable().optional(),
  tail: positioningTailSchema, features: z.record(z.union([z.number().finite(), z.string(), z.null()])).optional(), state: z.string(),
  crowding: positioningCrowdingSchema, as_of: z.string().datetime({ offset: true }), input_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  reason: z.string().nullable().optional(),
}).strict()
export const positioningSchema = z.union([positioningLegacySchema, positioningLegacySchema.extend({
  feature_semantics: z.literal('binance-research-proxy.v1'), live_observation: positioningFullObservationSchema.nullable(),
}).strict()])
export type Positioning = z.infer<typeof positioningSchema>
const historicalWindow = z.object({ status: z.literal('available'), probabilities, horizon_seconds: z.number().int().positive(),
  threshold_fraction: decimal, window_start: z.string().datetime({ offset: true }), window_end: z.string().datetime({ offset: true }),
}).passthrough()
// These are complete frozen source bodies: preserve all fields for their canonical hash.
const materials = z.object({ context: z.record(z.unknown()), direction_base_rate_ref: decisionSourceRefV1Schema,
  direction_base_rate_path: z.literal('/direction_base_rate'), direction_base_rate: z.object({ status: z.literal('available'),
    inst_id: z.string().min(1), horizon_seconds: z.number().int().positive(), threshold_fraction: decimal,
    as_of: z.string().datetime({ offset: true }), window_90d: historicalWindow }).passthrough(),
}).passthrough()
const derivation = z.object({ research_materials_ref: decisionSourceRefV1Schema, admission_ref: decisionSourceRefV1Schema,
  final_target_ref: decisionSourceRefV1Schema, comparison_ref: decisionSourceRefV1Schema }).passthrough()
export const perpetualForecastBasisSchema = z.object({ schema_version: z.literal('perpetual-forecast-basis.v1'),
  run_id: z.string().min(1), horizon: decisionHorizonV2Schema, research_materials_ref: decisionSourceRefV1Schema,
  research_materials: materials, research_materials_json: z.string().optional(), derivation, market_distribution_ref: decisionSourceRefV1Schema,
  baseline_window: z.literal('window_90d'), baseline_probabilities: probabilities, model_probabilities: probabilities.nullable(),
  positioning: positioningSchema.nullable().optional(),
  relation: z.enum(['equal', 'different', 'unknown']), max_absolute_difference_pp: decimal.nullable(),
  target_window: z.object({ window_start: z.string().datetime(), window_end: z.string().datetime(), threshold_fraction: decimal }).strict(),
}).strict()
export type PerpetualForecastBasis = z.infer<typeof perpetualForecastBasisSchema>
const same = (a: unknown, b: unknown) => canonical(a) === canonical(b)
const digits = (text: string) => (text.split('.')[1] ?? '').length
const scaled = (text: string, places: number) => BigInt(text.replace('.', '')) * 10n ** BigInt(places - digits(text))
const sameDecimal = (a: string, b: string) => {
  const places = Math.max(digits(a), digits(b))
  return scaled(a, places) === scaled(b, places)
}

export function compareBasisProbabilities(base: PerpetualForecastBasis['baseline_probabilities'], model: PerpetualForecastBasis['model_probabilities']) {
  const places = Math.max(...[...base, ...(model ?? [])].map(row => digits(row.value)))
  const unit = 10n ** BigInt(places)
  const read = (rows: typeof base) => {
    const values = new Map(rows.map(row => [row.outcome_id, scaled(row.value, places)]))
    if (rows.length !== 3 || values.size !== 3 || [...values.values()].some(v => v < 0n || v > unit)
      || [...values.values()].reduce((a, b) => a + b, 0n) !== unit) throw new Error('perpetual_forecast_basis_probabilities_invalid')
    return values
  }
  const prior = read(base)
  if (model === null) return { relation: 'unknown', difference: null }
  const estimate = read(model)
  const delta = [...prior].reduce((maximum, [key, value]) => {
    const change = value - estimate.get(key)!, absolute = change < 0n ? -change : change
    return absolute > maximum ? absolute : maximum
  }, 0n) * 100n
  const padded = delta.toString().padStart(places + 1, '0')
  const difference = places ? `${padded.slice(0, -places)}.${padded.slice(-places)}`.replace(/\.?0+$/, '') : padded
  return { relation: delta === 0n ? 'equal' : 'different', difference: difference || '0' }
}

async function materialsDigest(basis: PerpetualForecastBasis): Promise<string> {
  const raw = basis.research_materials_json
  if (raw === undefined) return hash(basis.research_materials)
  let parsed: unknown
  try { parsed = JSON.parse(raw) } catch { throw new Error('perpetual_forecast_basis_binding_mismatch') }
  if (!same(parsed, basis.research_materials)) throw new Error('perpetual_forecast_basis_binding_mismatch')
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw))
  return Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('')
}

export async function checkForecastBasis(value: PerpetualAdviceView) {
  const basis = value.forecast_basis
  if (!basis) return
  const { target, frozen_forecast: frozen, snapshot, market_distribution: market } = value
  if (!target || !frozen || !snapshot || !market || !snapshot.bindings.derivation) throw new Error('perpetual_forecast_basis_original_missing')
  const source = basis.research_materials, prior = source.direction_base_rate, window = prior.window_90d
  if (basis.positioning) {
    const conditional = source.positioning_conditional
    if (!conditional || typeof conditional !== 'object' || Array.isArray(conditional)
      || (['status', 'model_version', 'probabilities', 'as_of', 'input_sha256', 'tail', 'crowding', 'state', 'reference_probabilities', 'features', 'reason', 'feature_semantics', 'live_observation'] as const)
        .some(key => Object.prototype.hasOwnProperty.call(conditional, key) !== Object.prototype.hasOwnProperty.call(basis.positioning, key)
          || !same((basis.positioning as Record<string, unknown>)[key], (conditional as Record<string, unknown>)[key]))
      || Date.parse(basis.positioning.as_of) > Date.parse(frozen.forecast_as_of)
      || ('live_observation' in basis.positioning && basis.positioning.live_observation
        && Date.parse(basis.positioning.live_observation.as_of) > Date.parse(frozen.forecast_as_of))) throw new Error('perpetual_forecast_basis_positioning_mismatch')
  }
  const comparison = compareBasisProbabilities(basis.baseline_probabilities, basis.model_probabilities)
  if (basis.run_id !== value.run_id || basis.horizon !== value.horizon
    || !same(source.context, snapshot.context) || prior.inst_id !== value.partition.instrument_id.replace(/^okx:/, '')
    || prior.horizon_seconds !== target.duration_seconds || window.horizon_seconds !== target.duration_seconds
    || !sameDecimal(prior.threshold_fraction, target.threshold_fraction) || !sameDecimal(window.threshold_fraction, target.threshold_fraction)
    || !same(basis.target_window, { window_start: target.window_start, window_end: target.window_end, threshold_fraction: target.threshold_fraction })
    || !same(basis.market_distribution_ref, frozen.market_distribution_ref)
    || !same(basis.derivation.research_materials_ref, basis.research_materials_ref)
    || !same(basis.derivation.final_target_ref, snapshot.bindings.final_target)
    || !same(basis.derivation.comparison_ref, snapshot.bindings.comparison)
    || !same(source.direction_base_rate_ref, basis.derivation.admission_ref)
    || !same(basis.baseline_probabilities, window.probabilities) || !same(basis.model_probabilities, market.direction_distribution.probabilities)
    || basis.relation !== comparison.relation || basis.max_absolute_difference_pp !== comparison.difference
    || Date.parse(window.window_start) >= Date.parse(window.window_end) || Date.parse(window.window_end) > Date.parse(prior.as_of)
    || Date.parse(prior.as_of) > Date.parse(frozen.forecast_as_of)
    || await hash(basis.derivation) !== snapshot.bindings.derivation.hash
    || await materialsDigest(basis) !== basis.research_materials_ref.hash) throw new Error('perpetual_forecast_basis_binding_mismatch')
}
