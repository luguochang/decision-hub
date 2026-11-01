"""Native continuable child briefs; ownership and budgets stay with the frozen request."""
from __future__ import annotations

import json
from typing import Any


def specialist_delegation(request: Any, materials: dict[str, Any]) -> str:
    if not any(role in materials for role in (
        'positioning_conditional', 'macro_liquidity_context'
    )):
        return ''
    plan = dict(tool='subagent', first_pass=[
        dict(role='macro_liquidity', material_keys=['macro_liquidity_context'], brief=(
            'Independent macro_liquidity specialist and root-cause researcher. First pass reads '
            'only the frozen macro liquidity group and its event catalog, exact target context '
            'and owned declared capability slots. Explain liquidity, dollar, real yields, credit '
            'and release timing; distinguish observed facts, revised non-PIT data, mechanisms '
            'and unknowns. Do not read positioning inputs or the other child opinion first. '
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
    return ('Call the existing native continuable subagent tool for BOTH first_pass briefs; '
        'retain their actual session IDs. These two roles combine the existing root-cause and '
        'opposing-mechanism responsibilities. Assign only exact matching canonical requirement '
        'IDs and allowed capability routes; do not expand permissions. Do not send the complete '
        'material block to either first-pass child. Resolve material_keys and their original '
        'catalog citations from the frozen block. Then follow cross_review using the same child '
        'sessions before synthesis, within the original aggregate tool, subagent, cost and '
        'deadline budgets, preserving the existing independent publication reviewer. A missing '
        'material or remaining allowance is an explicit gap, never a claimed completed role.\n'
        'MACRO_POSITIONING_DELEGATION='+json.dumps(plan, ensure_ascii=False, separators=(',', ':'))
        +'\n')
