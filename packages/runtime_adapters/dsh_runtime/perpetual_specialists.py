"""Native continuable child briefs; ownership and budgets stay with the frozen request."""
from __future__ import annotations

import json
from typing import Any


def _peer_input_policy() -> dict[str, Any]:
    return dict(schema_version='specialist-peer-input-policy.v1',
        recipients=['macro_liquidity', 'positioning'],
        allowed_sources=['both_completed_first_pass_originals', 'designated_frozen_opposite_group'],
        opposite_material_keys=dict(macro_liquidity='positioning_conditional',
            positioning='macro_liquidity_context'),
        preserve_originals=['refs', 'hashes', 'timestamps', 'first_pass_output_text'],
        reuse_actual_first_pass_sessions=True, require_both_first_passes_terminal=True,
        forbidden_sources=['root_new_acquisitions', 'reports_outside_two_first_pass_originals'],
        forbidden_without_ids=True, root_new_acquisition_use='root_synthesis_only')


def _peer_input_instructions() -> str:
    return ('Before any peer send_message to either child, apply peer_input_policy. Send '
        'only the two completed first-pass original outputs and the designated '
        'frozen opposite group, '
        'preserving their original refs, hashes and timestamps and the same actual session IDs. '
        'Do not append ROOT new acquisitions or outside third-party reports, '
        'including no-ID scalar summaries or paraphrases, even when ROOT acquired them legally. '
        'ROOT new acquisitions are for ROOT synthesis only, never specialist peer inputs. '
        'Do not merge them into first-pass outputs or frozen groups. '
        'Keep the existing cross-review ordering, capabilities, budgets, deadlines and '
        'independent publication review process.\n')


def _draft_authoring_instructions() -> str:
    return ('CONCISE_DRAFT_AUTHORING=complete.v1. Before synthesis prepare, '
        'keep each complete draft concise. Reuse a local_id reference only for an identical '
        'local assumption role, semantics, conditions and evidence. Do not merge distinct '
        'assumptions. Use short statements instead of repeating long report prose. '
        'Use existing authenticated server ref/hash in draft reference fields; '
        'do not copy original bodies into draft prose. Preserve bodies required by other schemas '
        'and every required field and required ref occurrence. Do not recast observed facts as '
        'assumptions. Preserve all causal conditions, evidence/data, roles, unknowns, '
        'invalidation and validity times. For each complete draft attempt, issue one direct '
        'decision_hub_synthesis_submit(action=prepare) call with the complete typed draft, '
        'without surrounding long narration. Keep the existing revision/review/finalize sequence '
        'and original output limit, reasoning setting, tool permissions, aggregate budget '
        'and deadline.\n')


def specialist_delegation(request: Any, materials: dict[str, Any]) -> str:
    if not any(role in materials for role in (
        'positioning_conditional', 'macro_liquidity_context'
    )):
        return ''
    plan = dict(schema_version='native-macro-positioning-delegation.v2', tool='subagent',
        peer_input_policy=_peer_input_policy(),
        root_owned_requirement_ids=[row.requirement_id for row in request.evidence_requirements
            if row.requirement_id in (
                'macro_transmission', 'cross_asset_confirmation', 'usd_reserve_balances')],
        first_pass=[
        dict(role='macro_liquidity', material_keys=['macro_liquidity_context'], brief=(
            'Independent macro_liquidity specialist and root-cause researcher. First pass reads '
            'only the frozen macro liquidity group and its event catalog, exact target context '
            'and original catalog citations. Throughout this child session, including '
            'cross-review continuations, it has no legacy live acquisition assignment. '
            'Do not call market, official or web acquisition routes. Pure skill instructions '
            'are allowed. In cross-review only, additionally read both first-pass results '
            'and the cited frozen opposite material. Explain liquidity, dollar, real yields, '
            'credit and release timing; distinguish observed facts, revised '
            'non-PIT data, mechanisms and unknowns. Do not read positioning inputs or the '
            'other child opinion first. '
            'Return cited causal chain, counterevidence and unknowns; never invent an edge.')),
        dict(role='positioning', material_keys=['positioning_conditional'], brief=(
            'Independent positioning specialist and opposing-mechanism researcher. First pass '
            'reads only the frozen positioning group, exact target context and owned declared '
            'capability slots. Challenge leveraged flow explanations, crowding, funding, OI and '
            'conditional qualification. Distinguish reference estimates from qualified '
            'probabilities. '
            'Do not read macro inputs or the other child opinion first. Return cited opposing '
            'mechanisms, crowding state, why, and unknowns; never invent a signal.')),
    ], cross_review=dict(reuse_first_pass_sessions=True, before_synthesis=True,
        instructions=('After BOTH independent first-pass results terminate, continue each same '
            'child session with the other first-pass result and the cited opposite material. '
            'Ask each to challenge timing, causal attribution, missing evidence and probability '
            'adjustments; retain disagreements. Await both cross-review results before '
            'synthesis.')),
        budget=request.execution_budget.model_dump(mode='json'))
    return (_draft_authoring_instructions() + _peer_input_instructions() +
        'Call the existing native continuable subagent tool for BOTH first_pass briefs; '
        'retain their actual session IDs. These two roles combine the existing root-cause and '
        'opposing-mechanism responsibilities. ROOT independently completes '
        'root_owned_requirement_ids using their original request actor_id and exact allowed '
        'routes; do not delegate these '
        'acquisitions to the macro '
        'child in any turn or drop the requirements. ROOT retains responsibility for all other '
        'canonical requirements not assigned to positioning. This execution ownership '
        'does not rewrite canonical actor_id or allowed capability routes. Assign exact '
        'requirement IDs and allowed capability routes to the positioning first-pass child; '
        'do not expand '
        'permissions. Do not send the complete '
        'material block to either first-pass child. Resolve material_keys and their original '
        'catalog citations from the frozen block. Then follow cross_review using the same child '
        'sessions before synthesis, within the original aggregate tool, subagent, cost and '
        'deadline budgets, preserving the existing independent publication reviewer. A missing '
        'material or remaining allowance is an explicit gap, never a claimed completed role.\n'
        'MACRO_POSITIONING_DELEGATION='+json.dumps(plan, ensure_ascii=False, separators=(',', ':'))
        +'\n')
