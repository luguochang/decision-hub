// 明确合成的v4业务投影；不代表原生研究、执行核验或真实PAPER成交。
import { reportFixture } from './reportFixture'
import { longReportFixture } from './reportLongFixture'
import { activationRequirements, activationUnknowns, continueWatchIds, recheckIds, releaseIds, selectionInterpretation } from './reportActivationPolicy'
import type { RequirementId } from './reportActivationTypes'

function requirements(ids: readonly RequirementId[]) {
  return ids.map(id => ({ id, description: activationRequirements[id], status: 'unverified' }))
}
export function activationReportFixture(horizon: '4h' | '24h' | '72h' = '4h'): Record<string, unknown> {
  const raw = (horizon === '4h' ? reportFixture() : longReportFixture(horizon)) as unknown as Record<string, unknown>
  const plan = raw.plan as Record<string, unknown>, forecast = plan.forecast as Record<string, unknown>
  const probabilities = { up: .37, down: .38, neutral: .25 }
  Object.assign(plan, { schema_version: 4, selected_side: 'short', watch_reasons: [], release_conditions: [], inputs_sha256: 'e'.repeat(64), forecast_sha256: 'd'.repeat(64), cost_inputs_sha256: 'c'.repeat(64) })
  forecast.probabilities = { ...probabilities }
  for (const view of forecast.views as Record<string, unknown>[]) view.probabilities = { ...probabilities }
  forecast.input_manifest = { ...((forecast.input_manifest ?? {}) as Record<string, unknown>), evidence_sha256: 'f'.repeat(64) }
  plan.activation = {
    schema_version: 1, state: 'unactivated', execution_authorized: false, selected_candidate: 'short',
    source_binding: { inputs_sha256: plan.inputs_sha256, forecast_sha256: plan.forecast_sha256, costs_sha256: plan.cost_inputs_sha256, evidence_sha256: 'f'.repeat(64) },
    selection_audit: { policy: 'unique_direction_geometry_positive_target_v1', directional_leaders: ['down'], probabilities: { ...probabilities },
      geometry_valid: true, target_net_return: '0.048975', shared_evidence_source_ids: ['source-1'], view_independence: 'not_established', calibrated: false, historical_point_in_time: false, interpretation: selectionInterpretation },
    sides: (['long', 'short'] as const).map(side => ({ side, candidate_status: side === 'short' ? 'selected' : 'not_selected', state: 'unactivated', price_trigger_authorizes: false, continue_watch: requirements(continueWatchIds), release_requirements: requirements(releaseIds) })),
    unknown_factors: structuredClone(activationUnknowns), recheck_requirements: requirements(recheckIds),
  }
  return raw
}
