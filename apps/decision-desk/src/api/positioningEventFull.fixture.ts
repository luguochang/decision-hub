export const eventFull = () => ({ schema_version: 'positioning-events.v1', as_of: '2026-11-02T12:00:00Z', catalog: [], uncovered_families: [], events: [{
  event_key: 'pce:full', family: 'pce', title: 'PCE完整背景', phase: null, scheduled_at: '2026-11-03T12:00:00Z',
  known_at: '2026-11-02T12:00:00Z', source_url: 'https://www.bea.gov/', grade: null, requested_grade: 'S',
  card_state: 'volatility_only', due_at: '2026-10-31T12:00:00Z', consensus_value: null, consensus_status: 'expected_unknown',
  probabilities: null, scenarios: [], volatility_context: { measured_vol_ratio: null, sample_count: 0, coverage: {} },
  dvol: null, crowding: null, protective_guidance: '预期未知，方向保持未知。', gaps: [],
  market_context: { as_of: '2026-11-02T12:00:00Z', status: 'available', symbol: 'BTCUSDT', dvol: 42,
    crowding: { long: null, short: null }, source_url: 'https://www.deribit.com/',
    gaps: ['positioning_full_missing:funding_okx:reference_90d_incomplete'],
    feature_semantics: 'positioning-live-full.v2', state: 'unknown' },
}] })
