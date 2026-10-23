import type { activationRequirements, activationUnknowns } from './reportActivationPolicy'
import type { Probabilities } from './reportTypes'

export type RequirementId = keyof typeof activationRequirements
export type ActivationRequirement = { id: RequirementId; description: string; status: 'unverified' }
export type ActivationUnknown = (typeof activationUnknowns)[number]
export type SideActivation = {
  side: 'long' | 'short'; candidate_status: 'selected' | 'not_selected' | 'watch'
  state: 'unactivated'; price_trigger_authorizes: false
  continue_watch: ActivationRequirement[]; release_requirements: ActivationRequirement[]
}
export type PlanActivation = {
  schema_version: 1; state: 'unactivated'; execution_authorized: false; selected_candidate: 'long' | 'short' | 'watch'
  source_binding: { inputs_sha256: string; forecast_sha256: string; costs_sha256: string; evidence_sha256: string }
  selection_audit: {
    policy: 'unique_direction_geometry_positive_target_v1'; directional_leaders: (keyof Probabilities)[]
    probabilities: Probabilities; geometry_valid: boolean; target_net_return: string | null
    shared_evidence_source_ids: string[]; view_independence: 'not_established'
    calibrated: false; historical_point_in_time: false; interpretation: string
  }
  sides: SideActivation[]; unknown_factors: ActivationUnknown[]; recheck_requirements: ActivationRequirement[]
}
