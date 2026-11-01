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
export const positioningSchema = z.object({ status: z.enum(['qualified', 'not_qualified', 'unavailable']), model_version: z.string().nullable(),
  probabilities: positioningProbabilitiesSchema.nullable(), reference_probabilities: positioningProbabilitiesSchema.nullable().optional(),
  tail: positioningTailSchema, features: z.record(z.union([z.number().finite(), z.string(), z.null()])).optional(), state: z.string(),
  crowding: positioningCrowdingSchema, as_of: z.string().datetime({ offset: true }), input_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  reason: z.string().nullable().optional(),
}).strict()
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
      || (['status', 'model_version', 'probabilities', 'as_of', 'input_sha256', 'tail', 'crowding', 'state', 'reference_probabilities', 'features', 'reason'] as const)
        .some(key => Object.prototype.hasOwnProperty.call(conditional, key) !== Object.prototype.hasOwnProperty.call(basis.positioning, key)
          || !same(basis.positioning![key], (conditional as Record<string, unknown>)[key]))
      || Date.parse(basis.positioning.as_of) > Date.parse(frozen.forecast_as_of)) throw new Error('perpetual_forecast_basis_positioning_mismatch')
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
