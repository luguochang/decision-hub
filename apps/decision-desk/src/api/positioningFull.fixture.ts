export const at = '2026-11-02T12:00:00Z'
export const fullObservation = () => ({
  schema_version: 'positioning-full-features.v2', feature_semantics: 'positioning-live-full.v2', as_of: at,
  values: { f3: null, f3_percentile: null, funding: null, funding_previous_24h: null, f1_24h: -0.09 },
  crowding: { long: null, short: null }, state: 'unknown',
  state_conditions: { A: 'unknown', B: 'unknown', C: 'unknown', D: 'unknown' },
  missing: ['funding_okx:reference_90d_incomplete', 'liquidation_confirmation'], reasons: {},
  funding: { schema_version: 'positioning-funding.v2', as_of: at, f3: null, f3_percentile: null, funding: null,
    funding_previous_24h: null, paired_reference_count: 0, semantics: 'current_indicative_vs_realized_history',
    missing: ['funding_okx:reference_90d_incomplete'], per_venue: Object.fromEntries(['binance', 'okx'].map(venue => [venue, {
      reference_count: 0, mean: null, std: null, z: null, current_rate: null, previous_rate: null,
      cadence_seconds: null, coverage_start: null, coverage_end: null, current_settlement_at: null, previous_settlement_at: null,
    }])) },
  liquidation_confirmation: { truth: 'unknown', evidence: null, reasons: ['positioning_liquidation_confirmation_unavailable'] },
  config_sha256: 'c'.repeat(64), input_sha256: 'f'.repeat(64), input_ref: 'D:/full/inputs/f.json',
})
export const proxy = () => ({ status: 'not_qualified', model_version: 'positioning-model.v1', probabilities: { up: .4, neutral: .2, down: .4 },
  reference_probabilities: { up: .5, neutral: .2, down: .3 }, tail: { up_3pct: null, down_3pct: .1, up_5pct: null, down_5pct: null },
  crowding: { long: .9, short: .3 }, state: 'C', as_of: at, input_sha256: 'a'.repeat(64), reason: '条件模型未通过验证' })
export function fullReady() {
  const full = fullObservation(), before = '2026-11-02T11:00:00Z'
  Object.assign(full.values, { f3: -2, f3_percentile: .1, funding: -.001, funding_previous_24h: .001 })
  Object.assign(full.funding, { f3: -2, f3_percentile: .1, funding: -.001, funding_previous_24h: .001, paired_reference_count: 270, missing: [] })
  Object.assign(full, { state: 'C', crowding: { long: .4, short: .8 }, state_conditions: { A: 'false', B: 'false', C: 'true', D: 'unknown' }, missing: [],
    liquidation_confirmation: { truth: 'true', reasons: [], evidence: { symbol: 'BTCUSDT', window_start: before, window_end: at, known_at: at,
      percentile99: 100, value: 200, reference_hours: 168, kind: 'current',
      reference: { schema_version: 'positioning-liquidation.v1', symbol: 'BTCUSDT', as_of: at, status: 'ready', observed_hours: 169,
        partial_hours: 0, gap_hours: 0, reference_hours: 168, reference_sha256: 'd'.repeat(64), state_sha256: 'e'.repeat(64),
        observation_sha256: 'a'.repeat(64), observation_ref: 'D:/full/liquidation/observation.json' },
      risk: { liquidation_complete: true, liquidation_reference_hours: 168, liquidation_long_1h: 200, liquidation_short_1h: 20, liquidation_percentile99: 100 } } } })
  return full
}
const overviewProxy = () => { const { input_sha256: _input, reason: _reason, ...value } = proxy(); return value }
export const overview = () => ({ schema_version: 'positioning-overview.v2', owner_id: 'owner', as_of: at,
  model: { status: 'not_qualified', model_version: 'positioning-model.v1', training_cutoff: at, reasons: ['validation_not_passed'] },
  instruments: [{ ...overviewProxy(), symbol: 'BTCUSDT', instrument_id: 'BTC-USDT-SWAP', metrics: [], gaps: [],
    feature_semantics: 'binance-research-proxy.v1', live_observation: fullObservation(), alerts: [{
      rule_id: 'liquidation.spike', state: 'active', observed_at: at, message: '已确认单边清算超过历史阈值。',
      alarm_kind: 'positioning_observation', observation_message: '已确认单边清算超过历史阈值。',
      protection: { status: 'not_qualified', message: null, qualification_ref: null,
        reason: 'positioning_full_state_protection_not_qualified' },
    }] }],
})
