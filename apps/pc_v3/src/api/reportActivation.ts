import type { PlanActivation, RequirementId, ActivationRequirement, SideActivation } from './reportActivationTypes'
import type { ReportPlan } from './reportTypes'
import { activationRequirements, activationUnknowns, continueWatchIds, recheckIds, releaseIds, selectionInterpretation } from './reportActivationPolicy'
import { array, bad, decimal, object, probabilities, sha, text, texts } from './reportValidation'

function strict(value: unknown, keys: readonly string[]): Record<string, unknown> {
  const raw = object(value), names = Object.keys(raw)
  if (names.length !== keys.length || names.some(key => !keys.includes(key))) return bad()
  return raw
}
function sameTexts(actual: unknown, expected: readonly string[]): string[] {
  const values = texts(actual)
  if (values.length !== expected.length || values.some((value, i) => value !== expected[i])) return bad()
  return values
}
function requirements(value: unknown, ids: readonly RequirementId[]): ActivationRequirement[] {
  const values = array(value)
  if (values.length !== ids.length) return bad()
  return values.map((item, i) => {
    const raw = strict(item, ['id', 'description', 'status']), id = ids[i]
    if (raw.id !== id || raw.description !== activationRequirements[id] || raw.status !== 'unverified') return bad()
    return { id, description: text(raw.description), status: 'unverified' }
  })
}
function selectedFromPolicy(plan: ReportPlan, leaders: readonly string[]): ReportPlan['selected_side'] {
  const preferred = leaders.length === 1 ? leaders[0] === 'up' ? 'long' : leaders[0] === 'down' ? 'short' : null : null
  if (!preferred || !plan.long.geometry_valid || !plan.short.geometry_valid) return 'watch'
  const net = plan[preferred].target_scenario?.net_return
  if (net === undefined) return 'watch'
  const original = decimal(net)
  return !original.startsWith('-') && /[1-9]/.test(original.split(/[eE]/)[0]) ? preferred : 'watch'
}
function selection(value: unknown, plan: ReportPlan): PlanActivation['selection_audit'] {
  const raw = strict(value, ['policy', 'directional_leaders', 'probabilities', 'geometry_valid', 'target_net_return', 'shared_evidence_source_ids', 'view_independence', 'calibrated', 'historical_point_in_time', 'interpretation'])
  const p = probabilities(raw.probabilities), directions = ['up', 'down', 'neutral'] as const
  if (raw.policy !== 'unique_direction_geometry_positive_target_v1' || raw.view_independence !== 'not_established' || raw.calibrated !== false || raw.historical_point_in_time !== false || raw.interpretation !== selectionInterpretation) return bad()
  if (directions.some(key => p[key] !== plan.forecast.probabilities[key])) return bad()
  const leaders = directions.filter(key => p[key] === Math.max(...Object.values(p)))
  sameTexts(raw.directional_leaders, leaders)
  if (plan.selected_side !== selectedFromPolicy(plan, leaders)) return bad()
  const chosen = plan.selected_side === 'watch' ? null : plan[plan.selected_side]
  const target = chosen?.target_scenario?.net_return ?? null
  if (raw.geometry_valid !== (plan.long.geometry_valid && plan.short.geometry_valid) || raw.target_net_return !== target) return bad()
  const common = [...new Set(plan.forecast.views[0].evidence_source_ids)].filter(id => plan.forecast.views.every(view => view.evidence_source_ids.includes(id))).sort()
  return { policy: raw.policy, directional_leaders: leaders, probabilities: p, geometry_valid: raw.geometry_valid as boolean, target_net_return: target,
    shared_evidence_source_ids: sameTexts(raw.shared_evidence_source_ids, common), view_independence: raw.view_independence,
    calibrated: false, historical_point_in_time: false, interpretation: selectionInterpretation }
}
function sides(value: unknown, plan: ReportPlan): SideActivation[] {
  const values = array(value)
  if (values.length !== 2) return bad()
  return (['long', 'short'] as const).map((side, i) => {
    const raw = strict(values[i], ['side', 'candidate_status', 'state', 'price_trigger_authorizes', 'continue_watch', 'release_requirements'])
    const status = plan.selected_side === 'watch' ? 'watch' : side === plan.selected_side ? 'selected' : 'not_selected'
    if (raw.side !== side || raw.candidate_status !== status || raw.state !== 'unactivated' || raw.price_trigger_authorizes !== false) return bad()
    return { side, candidate_status: status, state: 'unactivated', price_trigger_authorizes: false,
      continue_watch: requirements(raw.continue_watch, continueWatchIds), release_requirements: requirements(raw.release_requirements, releaseIds) }
  })
}
export function parseActivation(value: unknown, original: Record<string, unknown>, plan: ReportPlan): PlanActivation {
  const raw = strict(value, ['schema_version', 'state', 'execution_authorized', 'selected_candidate', 'source_binding', 'selection_audit', 'sides', 'unknown_factors', 'recheck_requirements'])
  if (raw.schema_version !== 1 || raw.state !== 'unactivated' || raw.execution_authorized !== false || raw.selected_candidate !== plan.selected_side) return bad()
  const binding = strict(raw.source_binding, ['inputs_sha256', 'forecast_sha256', 'costs_sha256', 'evidence_sha256'])
  const manifest = object(object(original.forecast).input_manifest)
  const expected = { inputs_sha256: sha(original.inputs_sha256), forecast_sha256: sha(original.forecast_sha256), costs_sha256: sha(original.cost_inputs_sha256), evidence_sha256: sha(manifest.evidence_sha256) }
  for (const key of Object.keys(expected) as (keyof typeof expected)[]) if (sha(binding[key]) !== expected[key]) return bad()
  const unknowns = array(raw.unknown_factors)
  if (unknowns.length !== activationUnknowns.length) return bad()
  const factors = activationUnknowns.map((expected, i) => {
    const item = strict(unknowns[i], ['factor', 'knowledge', 'effect', 'requirement'])
    if (Object.entries(expected).some(([key, value]) => item[key] !== value)) return bad()
    return { ...expected }
  })
  return { schema_version: 1, state: 'unactivated', execution_authorized: false, selected_candidate: plan.selected_side,
    source_binding: expected, selection_audit: selection(raw.selection_audit, plan), sides: sides(raw.sides, plan),
    unknown_factors: factors, recheck_requirements: requirements(raw.recheck_requirements, recheckIds) }
}
