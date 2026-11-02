// @vitest-environment jsdom
import { webcrypto } from 'node:crypto'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import fixture from '../../../../artifacts/d2-perp-advice-ui/pure-presentation-fixture.json'
import { settingsApi } from './decisionSettings'
import { decisionBodyHash as hash } from './decisionOriginals'
import { perpetualAdviceApi, type PerpetualAdviceSelection } from './perpetualAdvice'
import { fullObservation, proxy } from './positioningFull.fixture'

const selection = fixture.selection as PerpetualAdviceSelection
beforeEach(() => {
  vi.stubGlobal('crypto', webcrypto)
  vi.spyOn(settingsApi, 'session').mockReturnValue({ owner_id: selection.owner_id, csrf_token: 'read', expires_at: '2099-01-01T00:00:00Z' })
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })
async function boundAdvice() {
  const value = structuredClone(fixture.value), asOf = '2026-01-01T00:00:00Z'
  const full = fullObservation(); full.as_of = asOf; full.funding.as_of = asOf
  const positioning = { ...proxy(), as_of: asOf, feature_semantics: 'binance-research-proxy.v1', live_observation: full }
  const probabilities = [{ outcome_id: 'up', value: '0.34' }, { outcome_id: 'neutral', value: '0.33' }, { outcome_id: 'down', value: '0.33' }]
  const baseline = { status: 'available', inst_id: 'BTC-USDT-SWAP', horizon_seconds: 14400, threshold_fraction: value.target.threshold_fraction,
    as_of: asOf, window_90d: { status: 'available', probabilities, horizon_seconds: 14400, threshold_fraction: value.target.threshold_fraction,
      window_start: '2025-10-01T00:00:00Z', window_end: asOf } }
  const admission = { ref: 'admission', hash: 'a'.repeat(64) }
  const materials = { context: value.snapshot.context, direction_base_rate: baseline, direction_base_rate_ref: admission,
    direction_base_rate_path: '/direction_base_rate', positioning_conditional: structuredClone(positioning) }
  const materialsRef = { ref: 'materials', hash: await hash(materials) }
  const derivation = { research_materials_ref: materialsRef, admission_ref: admission,
    final_target_ref: value.snapshot.bindings.final_target, comparison_ref: value.snapshot.bindings.comparison }
  const ref = { ref: 'derivation', hash: await hash(derivation) }
  value.snapshot.bindings.derivation = ref; value.revision.bindings.derivation = ref
  const { snapshot_hash: _s, ...s } = value.snapshot; value.snapshot.snapshot_hash = await hash(s)
  const { payload_hash: _r, ...r } = value.revision; value.revision.payload_hash = await hash(r)
  return { ...value, forecast_basis: { schema_version: 'perpetual-forecast-basis.v1', run_id: value.run_id, horizon: value.horizon,
    research_materials_ref: materialsRef, research_materials: materials, derivation,
    market_distribution_ref: value.frozen_forecast.market_distribution_ref, baseline_window: 'window_90d',
    baseline_probabilities: probabilities, model_probabilities: value.market_distribution.direction_distribution.probabilities,
    relation: 'different', max_absolute_difference_pp: '9.5', positioning,
    target_window: { window_start: value.target.window_start, window_end: value.target.window_end, threshold_fraction: value.target.threshold_fraction } } }
}
function serve(value: unknown) { vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(value)))) }
async function rebind(value: Awaited<ReturnType<typeof boundAdvice>>) {
  value.forecast_basis.research_materials_ref.hash = await hash(value.forecast_basis.research_materials)
  const ref = { ref: 'derivation', hash: await hash(value.forecast_basis.derivation) }
  value.snapshot.bindings.derivation = ref; value.revision.bindings.derivation = ref
  const { snapshot_hash: _s, ...s } = value.snapshot; value.snapshot.snapshot_hash = await hash(s)
  const { payload_hash: _r, ...r } = value.revision; value.revision.payload_hash = await hash(r)
}
it('reads the new frozen full observation through the real advice API without replacing proxy probabilities', async () => {
  serve(await boundAdvice())
  const read = (await perpetualAdviceApi.current(selection)).forecast_basis?.positioning
  expect(read).toHaveProperty('live_observation.input_sha256', 'f'.repeat(64))
  expect(read?.probabilities?.up).toBe(.4)
})
it('rejects changed full original identity even when every old proxy display field still matches', async () => {
  const value = await boundAdvice(); value.forecast_basis.positioning.live_observation.input_sha256 = 'b'.repeat(64)
  serve(value); await expect(perpetualAdviceApi.current(selection)).rejects.toThrow('positioning')
})
it('rejects optional full fields which were not frozen in the source', async () => {
  const value = await boundAdvice()
  Reflect.deleteProperty(value.forecast_basis.research_materials.positioning_conditional, 'live_observation')
  await rebind(value)
  serve(value); await expect(perpetualAdviceApi.current(selection)).rejects.toThrow('positioning')
})
it('rejects future full observation cutoff despite an unchanged admissible proxy cutoff', async () => {
  const value = await boundAdvice(), future = '2099-01-01T00:00:00Z'
  value.forecast_basis.positioning.live_observation.as_of = future
  value.forecast_basis.positioning.live_observation.funding.as_of = future
  Object.assign(value.forecast_basis.research_materials.positioning_conditional, value.forecast_basis.positioning)
  await rebind(value)
  serve(value); await expect(perpetualAdviceApi.current(selection)).rejects.toThrow('positioning')
})
