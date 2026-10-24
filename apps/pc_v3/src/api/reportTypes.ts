import type { PlanActivation } from './reportActivationTypes'

export type Probabilities = { up: number; down: number; neutral: number }
export type ReportHorizon = '4h' | '24h' | '72h'
export type LongWindowContext = {
  schema_version: 1; run_id: string; symbol: 'BTC-USDT-PERP' | 'ETH-USDT-PERP'; horizon: '24h' | '72h'; as_of: string; target_end: string
  crosses_utc_weekend: boolean; minute_window_start: string; minute_window_end: string
  hourly_window_start: string; hourly_window_end: string; funding_window_start: string; funding_window_end: string
  calendar_coverage: 'not_connected'; event_overlap: 'unknown'; liquidity: 'not_measured'; weekend_impact: 'unknown'
}
export type ReportSource = { observation_id: string; source_id: string; source_uri: string; known_at: string; content_sha256: string }
export type EvidenceItem = { role: 'key' | 'counter'; claim: string; quote: string; source_id: string; known_at: string; artifact_observation_id: string }
export type ReviewFinding = { severity: 'critical' | 'major' | 'minor'; message: string; evidence_source_ids: string[] }
export type Scenario = { exit_price: string; gross_return: string; taker_cost: string; signed_funding_estimate: string; net_return: string; holding_until: string }
export type Trigger = { valid_from: string; expires_at: string; lower_price: string; lower_inclusive: boolean; upper_price: string; upper_inclusive: boolean; expires_at_inclusive: false }
export type Invalidation = { stop_operator: 'le' | 'ge'; stop_price: string; expires_at: string; unentered_expiry: 'cancel'; entered_expiry: 'exit' }
export type SidePlan = { side: 'long' | 'short'; entry_price: string; stop_price: string; target_price: string; geometry_valid: boolean; stop_scenario: Scenario | null; target_scenario: Scenario | null; trigger: Trigger | null; invalidation: Invalidation | null }
export type ForecastView = { view_key: string; role: string; adjustment_reason: string; probabilities: Probabilities; evidence_source_ids: string[] }
export type ReportPlan = {
  schema_version: 1 | 2 | 3 | 4; reference_price: string; reference_at: string; reference_known_at: string; reference_source_id: string
  activation?: PlanActivation
  selected_side: 'long' | 'short' | 'watch'; watch_reasons: string[]; release_conditions: string[]
  expected_value: null; stop_hit_probability: null; take_profit_hit_probability: null
  geometry_label: string; sizing_basis: string; price_status: string; scenario_clock: string
  long: SidePlan; short: SidePlan
  forecast: { probabilities: Probabilities; base_rate: { probabilities: Probabilities; matched_count: number }; disagreement: number; calibration_label: string; views: ForecastView[]; long_window?: LongWindowContext; long_window_sha256?: string }
  costs: { policy: { policy_id: string; version: number; configured_at: string; taker_entry_rate: string; taker_exit_rate: string; source_uri: string; label: string }; quote: { funding_rate: string; known_at: string; funding_time: string; next_funding_time: string; source_id: string } }
  funding: { funding_rate: string; interval_microseconds: number; settlement_count: number; first_settlement: string | null; last_settlement: string | null; published_time_count: number; projected_time_count: number; clock_count_label: string; projection_label: string }
}
export type ReportData = {
  report_id: string; run_id: string; symbol: 'BTC-USDT-PERP' | 'ETH-USDT-PERP'; horizon: ReportHorizon
  as_of: string; target_end: string; created_at: string; plan: ReportPlan
  evidence: { items: EvidenceItem[] }; review: { verdict: 'approve'; summary: string; findings: ReviewFinding[] }; sources: ReportSource[]
}
