import type { SynthesisReviewContext } from '../final-review-gate.js';
import { assertSpecialistTemplate } from './specialist-exchange.js';
import { specialistCompletedOutputs, specialistRoleIndex, assertSpecialistSourceIdentity, specialistCompletionCurrent } from './specialist-sources.js';
import { specialistInvalid, assertSpecialistMaterialBudget } from './specialist-frozen-materials.js';
import { nativeCensusCanonical } from './native-conversation-census.js';
/** Bounded original data only: two frozen groups and two roles by two stages. */
export function specialistRootFields(context: SynthesisReviewContext): Record<string, unknown> {
    const state = context.specialists;
    if (!state)
        return specialistInvalid();
    assertSpecialistTemplate(state.template);
    if (state.sources)
        assertSpecialistSourceIdentity(state.sources, { runId: context.binding.runId, requestHash: context.binding.requestHash,
            sessionId: context.binding.sessionId, generation: context.binding.generation });
    const outputs = state.sources ? specialistCompletedOutputs(state.sources) : [];
    assertSpecialistMaterialBudget({ frozen_originals: state.template.originals, completed_outputs: outputs });
    if (outputs.length > 4 || state.template.originals.length !== 2
        || Buffer.byteLength(nativeCensusCanonical(state.template.originals), 'utf8') > 256000)
        return specialistInvalid();
    return { specialist_frozen_originals: state.template.originals,
        specialist_completed_outputs: outputs,
        specialist_role_bindings: state.sources ? specialistRoleIndex(state.sources) : [],
        specialist_native_prefixes: state.sources?.prefixes ?? [],
        specialist_turn_selectors: state.template.policy,
        specialist_all_started_turns_terminal: state.sources ? state.sources.all_started_turns_terminal
            && state.sources.live_all_started_turns_terminal && specialistCompletionCurrent(state.sources) : false };
}
export const specialistRootInstructions = '\nThe specialist_frozen_originals below retain the complete two server-frozen original bodies after compaction. '
    + 'The bounded specialist_completed_outputs preserve the exact completed original reports/finals and source generations, not a summary or proof of model understanding. '
    + 'Create the two declared specialists with the exact first_pass selector and fixed description decision-hub-specialist:<role>. '
    + 'After BOTH first-pass settled notices, send the exact peer_review selector to each SAME actual session. '
    + 'Do not append your own prose, evidence, fresh data or other reports. The trusted child context supplies the original role data automatically within unchanged budgets. '
    + 'A role index, absent output or terminal alone is not complete delivery or an approved specialist opinion. Keep failures, disagreements and unknowns visible.';
