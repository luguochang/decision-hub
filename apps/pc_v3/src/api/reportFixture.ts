// 明确合成的业务投影fixture，不是原生发布原件；无网络和市场数据。
export const reportIdFixture = 'report-' + 'a'.repeat(64)
const start = '2026-01-01T00:00:00Z', end = '2026-01-01T04:00:00Z', before = '2025-12-31T23:59:00Z'
const identity = { run_id: 'synthetic-run', symbol: 'BTC-USDT-PERP', horizon: '4h', as_of: start, target_end: end }
const probabilities = { up: .4, down: .2, neutral: .4 }
const scenario = (price: string) => ({ exit_price: price, gross_return: '0.05', taker_cost: '0.001025', signed_funding_estimate: '0', net_return: '0.048975', holding_until: end })
const side = (name: 'long' | 'short') => ({ side: name, entry_price: '100.00000001', stop_price: name === 'long' ? '98' : '102', target_price: name === 'long' ? '105' : '95', geometry_valid: true,
  stop_scenario: scenario(name === 'long' ? '98' : '102'), target_scenario: scenario(name === 'long' ? '105' : '95'),
  trigger: { valid_from: start, expires_at: end, lower_price: name === 'long' ? '98' : '100.00000001', lower_inclusive: name === 'short', upper_price: name === 'long' ? '100.00000001' : '102', upper_inclusive: name === 'long', expires_at_inclusive: false },
  invalidation: { stop_operator: name === 'long' ? 'le' : 'ge', stop_price: name === 'long' ? '98' : '102', expires_at: end, unentered_expiry: 'cancel', entered_expiry: 'exit' } })

export function reportFixture() {
  const evidence = Array.from({ length: 4 }, (_, i) => ({ role: i < 3 ? 'key' : 'counter', claim: `合成${i < 3 ? '证据' : '反证'}观点${i}`, quote: `原始合成引文${i}`, source_id: 'source-' + Math.min(i + 1, 3), known_at: before, artifact_observation_id: String(Math.min(i + 1, 3)).repeat(64) }))
  return { report_id: reportIdFixture, ...identity, created_at: end,
    plan: { ...identity, schema_version: 2, reference_price: '100.00000001', reference_at: before, reference_known_at: before, reference_source_id: 'synthetic:reference',
      selected_side: 'watch', watch_reasons: ['neutral_or_tied_direction'], release_conditions: ['重新研究并获得唯一占优方向', '新证据与独立复审通过前继续观望'],
      expected_value: null, stop_hit_probability: null, take_profit_hit_probability: null, geometry_label: '4h绝对终点收益价距工程规则，非首次触达分位', sizing_basis: '每1 USDT入场名义，非实际仓位', price_status: '理论未按tick/lot取整，PAPER未含滑点价差与深度', scenario_clock: '固定参考价入场并持有至目标时点，非整个触发区间收益',
      long: side('long'), short: side('short'), forecast: { ...identity, probabilities, base_rate: { probabilities: { up: .3, down: .2, neutral: .5 }, matched_count: 80 }, calibrated: false, calibration_label: '研究估计，未校准', disagreement: .2,
        views: [['macro', '宏观视角'], ['flows', '市场资金与衍生品'], ['price', '价格与反方核对']].map(([view_key, role]) => ({ ...identity, view_key, role, adjustment_reason: `合成${role}理由`, probabilities, evidence_source_ids: ['source-1'] })) },
      costs: { ...identity, policy: { policy_id: 'synthetic:paper-policy', version: 1, configured_at: before, taker_entry_rate: '0.0005', taker_exit_rate: '0.0005', source_uri: 'https://example.org/paper-policy', label: 'PAPER成本政策，非账户实测费率' }, quote: { symbol: identity.symbol, funding_rate: '0.0001', known_at: before, funding_time: '2026-01-01T05:00:00Z', next_funding_time: '2026-01-01T13:00:00Z', source_id: 'synthetic:funding' } },
      funding: { funding_rate: '0.0001', interval_microseconds: 28_800_000_000, settlement_count: 0, first_settlement: null, last_settlement: null, published_time_count: 0, projected_time_count: 0, clock_count_label: '已公布结算时钟不是独立费率报价', projection_label: '全部结算沿用同一冻结预估费率，非实际已结算成本' } },
    evidence: { ...identity, items: evidence }, review: { verdict: 'approve', summary: '合成独立审核通过，观望不代表可执行交易。', findings: [] },
    sources: Array.from({ length: 3 }, (_, i) => ({ observation_id: String(i + 1).repeat(64), source_id: 'source-' + (i + 1), source_uri: i === 0 ? 'https://example.org/source' : i === 1 ? 'feature-store://synthetic/source' : 'javascript:alert(1)', known_at: before, content_sha256: 'b'.repeat(64) })) }
}
