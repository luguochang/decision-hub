// @vitest-environment jsdom
import { expect, it } from 'vitest'
import { positioningSchema } from './perpetualForecastBasis'
import { positioningOverviewSchema } from './positioningOverview'
import { fullObservation, fullReady, overview, proxy } from './positioningFull.fixture'

it('v2 overview preserves complete full observations separately from unchanged proxy numbers', () => {
  const value = positioningOverviewSchema.parse(overview())
  expect(value.instruments[0].state).toBe('C')
  expect(value.instruments[0]).toHaveProperty('live_observation.state', 'unknown')
  expect(value.instruments[0]).toHaveProperty('live_observation.funding.per_venue.okx.reference_count', 0)
})
it('old positioning with no optional fields remains accepted, new pair is explicit and strict', () => {
  expect(positioningSchema.parse(proxy()).state).toBe('C')
  const value = positioningSchema.parse({ ...proxy(), feature_semantics: 'binance-research-proxy.v1', live_observation: fullObservation() })
  expect(value).toHaveProperty('live_observation.input_sha256', 'f'.repeat(64))
})
it('rejects unknown full versions and cross-track semantic substitution', () => {
  for (const patch of [{ schema_version: 'positioning-full-features.v3' },
    { feature_semantics: 'binance-research-proxy.v1' }, { unexpected: true }]) {
    const value = overview(); Object.assign(value.instruments[0].live_observation, patch)
    expect(positioningOverviewSchema.safeParse(value).success).toBe(false)
  }
  const value = overview(); value.instruments[0].feature_semantics = 'positioning-live-full.v2'
  expect(positioningOverviewSchema.safeParse(value).success).toBe(false)
})
it('fact-only observation alert does not require model qualification or invent protection text', () => {
  const value = positioningOverviewSchema.parse(overview())
  expect(value.instruments[0].alerts[0]).toHaveProperty('protection.message', null)
  expect(value.instruments[0].alerts[0]).toHaveProperty('alarm_kind', 'positioning_observation')
})
it('rejects missing second-source structure and nonfinite full values', () => {
  const value = overview()
  delete value.instruments[0].live_observation.funding.per_venue.okx
  expect(positioningOverviewSchema.safeParse(value).success).toBe(false)
  const bad = overview(); Object.assign(bad.instruments[0].live_observation.values, { f3: Infinity })
  expect(positioningOverviewSchema.safeParse(bad).success).toBe(false)
})
it('accepts a completely represented C confirmation and rejects a one-millisecond time-domain escape', () => {
  const value = overview(); value.instruments[0].live_observation = fullReady()
  const parsed = positioningOverviewSchema.parse(value)
  if (parsed.schema_version !== 'positioning-overview.v2') throw new Error('expected_full_overview')
  const evidence = parsed.instruments[0].live_observation?.liquidation_confirmation.evidence
  if (!evidence) throw new Error('expected_confirmed_evidence')
  evidence.window_end = '2026-11-02T12:00:00.001Z'
  expect(positioningOverviewSchema.safeParse(parsed).success).toBe(false)
})
it.each(['future', 'reversed'] as const)('rejects nested reference coverage outside its decision time domain: %s', damage => {
  const value = overview(), source = value.instruments[0].live_observation.funding.per_venue.okx
  Object.assign(source, { coverage_start: '2026-10-01T00:00:00Z',
    coverage_end: damage === 'future' ? '2099-01-01T00:00:00Z' : '2026-09-01T00:00:00Z' })
  expect(positioningOverviewSchema.safeParse(value).success).toBe(false)
})
it('retains upcoming current settlement metadata without treating it as an observed future reference', () => {
  const value = overview()
  Object.assign(value.instruments[0].live_observation.funding.per_venue.okx, { current_settlement_at: '2026-11-02T16:00:00Z' })
  expect(positioningOverviewSchema.safeParse(value).success).toBe(true)
})
