import type { ForecastView, Invalidation, ReportPlan, Scenario, SidePlan, Trigger } from './reportTypes'
import { parseLongWindow } from './reportLongWindow'
import { parseActivation } from './reportActivation'
import { array, bad, bool, decimal, integer, object, probabilities, sameIdentity, text, texts, timeKey, timestamp, type Identity } from './reportValidation'

function scenario(value: unknown, end: string): Scenario {
  const raw = object(value), holding = timestamp(raw.holding_until)
  if (timeKey(holding) !== timeKey(end)) return bad()
  return { exit_price: decimal(raw.exit_price, true), gross_return: decimal(raw.gross_return), taker_cost: decimal(raw.taker_cost, false, true), signed_funding_estimate: decimal(raw.signed_funding_estimate), net_return: decimal(raw.net_return), holding_until: holding }
}
function trigger(value: unknown, id: Identity): Trigger {
  const raw = object(value), start = timestamp(raw.valid_from), end = timestamp(raw.expires_at)
  if (timeKey(start) !== timeKey(id.as_of) || timeKey(end) !== timeKey(id.target_end) || raw.expires_at_inclusive !== false) return bad()
  return { valid_from: start, expires_at: end, lower_price: decimal(raw.lower_price, true), upper_price: decimal(raw.upper_price, true), lower_inclusive: bool(raw.lower_inclusive), upper_inclusive: bool(raw.upper_inclusive), expires_at_inclusive: false }
}
function invalidation(value: unknown, id: Identity, side: 'long' | 'short'): Invalidation {
  const raw = object(value), end = timestamp(raw.expires_at), operator = side === 'long' ? 'le' : 'ge'
  if (raw.stop_operator !== operator || timeKey(end) !== timeKey(id.target_end) || raw.unentered_expiry !== 'cancel' || raw.entered_expiry !== 'exit') return bad()
  return { stop_operator: operator, stop_price: decimal(raw.stop_price, true), expires_at: end, unentered_expiry: 'cancel', entered_expiry: 'exit' }
}
function side(value: unknown, id: Identity, name: 'long' | 'short', entry: string): SidePlan {
  const raw = object(value), valid = bool(raw.geometry_valid)
  if (raw.side !== name || raw.entry_price !== entry) return bad()
  const base = { side: name, entry_price: entry, stop_price: decimal(raw.stop_price), target_price: decimal(raw.target_price), geometry_valid: valid }
  if (!valid) {
    if (['stop_scenario', 'target_scenario', 'trigger', 'invalidation'].some(key => raw[key] !== null)) return bad()
    return { ...base, stop_scenario: null, target_scenario: null, trigger: null, invalidation: null }
  }
  const stop = scenario(raw.stop_scenario, id.target_end), target = scenario(raw.target_scenario, id.target_end)
  const activation = trigger(raw.trigger, id), cancel = invalidation(raw.invalidation, id, name)
  if (stop.exit_price !== raw.stop_price || target.exit_price !== raw.target_price || cancel.stop_price !== raw.stop_price || activation.lower_price !== (name === 'long' ? raw.stop_price : entry) || activation.upper_price !== (name === 'long' ? entry : raw.stop_price) || activation.lower_inclusive !== (name === 'short') || activation.upper_inclusive !== (name === 'long')) return bad()
  return { ...base, stop_scenario: stop, target_scenario: target, trigger: activation, invalidation: cancel }
}
function forecast(value: unknown, id: Identity, trusted: Set<string>): ReportPlan['forecast'] {
  const raw = sameIdentity(value, id), base = object(raw.base_rate), disagreement = raw.disagreement
  if (raw.calibrated !== false || typeof disagreement !== 'number' || !Number.isFinite(disagreement) || disagreement < 0 || disagreement > 1) return bad()
  const roles: Record<string, string> = { macro: '宏观视角', flows: '市场资金与衍生品', price: '价格与反方核对' }
  const views: ForecastView[] = array(raw.views).map(value => {
    const view = sameIdentity(value, id), key = text(view.view_key), role = text(view.role), cited = texts(view.evidence_source_ids)
    if (roles[key] !== role || cited.length === 0 || cited.some(source => !trusted.has(source))) return bad()
    return { view_key: key, role, adjustment_reason: text(view.adjustment_reason), probabilities: probabilities(view.probabilities), evidence_source_ids: cited }
  })
  if (views.length !== 3 || new Set(views.map(view => view.view_key)).size !== 3) return bad()
  return { probabilities: probabilities(raw.probabilities), base_rate: { probabilities: probabilities(base.probabilities), matched_count: integer(base.matched_count, 60) }, disagreement, calibration_label: text(raw.calibration_label), views, ...parseLongWindow(raw, id) }
}
function costs(value: unknown, id: Identity): ReportPlan['costs'] {
  const raw = sameIdentity(value, id), policy = object(raw.policy), quote = object(raw.quote)
  const configured = timestamp(policy.configured_at), known = timestamp(quote.known_at), first = timestamp(quote.funding_time), next = timestamp(quote.next_funding_time)
  if (quote.symbol !== id.symbol || timeKey(configured) >= timeKey(id.as_of) || timeKey(known) >= timeKey(id.as_of) || timeKey(first) >= timeKey(next) || policy.label !== 'PAPER成本政策，非账户实测费率') return bad()
  return { policy: { policy_id: text(policy.policy_id), version: integer(policy.version, 1), configured_at: configured, taker_entry_rate: decimal(policy.taker_entry_rate, false, true), taker_exit_rate: decimal(policy.taker_exit_rate, false, true), source_uri: text(policy.source_uri), label: policy.label }, quote: { funding_rate: decimal(quote.funding_rate), known_at: known, funding_time: first, next_funding_time: next, source_id: text(quote.source_id) } }
}
function funding(value: unknown, id: Identity, quote: ReportPlan['costs']['quote']): ReportPlan['funding'] {
  const raw = object(value), count = integer(raw.settlement_count), published = integer(raw.published_time_count), projected = integer(raw.projected_time_count), interval = integer(raw.interval_microseconds, 1)
  const first = raw.first_settlement === null ? null : timestamp(raw.first_settlement), last = raw.last_settlement === null ? null : timestamp(raw.last_settlement)
  if (raw.funding_rate !== quote.funding_rate || published + projected !== count || (count === 0 ? first !== null || last !== null : first === null || last === null || timeKey(first) <= timeKey(id.as_of) || timeKey(first) > timeKey(last) || timeKey(last) > timeKey(id.target_end)) || BigInt(interval) !== timeKey(quote.next_funding_time) - timeKey(quote.funding_time)) return bad()
  return { funding_rate: quote.funding_rate, interval_microseconds: interval, settlement_count: count, published_time_count: published, projected_time_count: projected, first_settlement: first, last_settlement: last, clock_count_label: text(raw.clock_count_label), projection_label: text(raw.projection_label) }
}
export function parsePlan(value: unknown, id: Identity, trusted: Set<string>): ReportPlan {
  const raw = sameIdentity(value, id), version = raw.schema_version, selected = raw.selected_side
  const at = timestamp(raw.reference_at), known = timestamp(raw.reference_known_at), entry = decimal(raw.reference_price, true)
  if ((version !== 4 && (id.horizon === '4h' ? version !== 1 && version !== 2 : version !== 3)) || !['long', 'short', 'watch'].includes(String(selected)) || timeKey(at) > timeKey(known) || timeKey(known) >= timeKey(id.as_of) || ['expected_value', 'stop_hit_probability', 'take_profit_hit_probability'].some(key => raw[key] !== null)) return bad()
  const reasons = texts(raw.watch_reasons), release = texts(raw.release_conditions), cost = costs(raw.costs, id)
  if ((selected === 'watch' && (!reasons.length || !release.length)) || (selected !== 'watch' && (reasons.length || release.length))) return bad()
  const plan: ReportPlan = { schema_version: version as ReportPlan['schema_version'], reference_price: entry, reference_at: at, reference_known_at: known, reference_source_id: text(raw.reference_source_id), selected_side: selected as ReportPlan['selected_side'], watch_reasons: reasons, release_conditions: release,
    expected_value: null, stop_hit_probability: null, take_profit_hit_probability: null, geometry_label: text(raw.geometry_label), sizing_basis: text(raw.sizing_basis), price_status: text(raw.price_status), scenario_clock: text(raw.scenario_clock), long: side(raw.long, id, 'long', entry), short: side(raw.short, id, 'short', entry), forecast: forecast(raw.forecast, id, trusted), costs: cost, funding: funding(raw.funding, id, cost.quote) }
  if (version === 4) return { ...plan, activation: parseActivation(raw.activation, raw, plan) }
  if ('activation' in raw) return bad()
  return plan
}
