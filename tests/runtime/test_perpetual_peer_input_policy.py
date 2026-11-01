"""Pure real-helper output contract for the observed extra ROOT-data appendix."""
from __future__ import annotations

from typing import Any

import pytest

from tests.runtime.test_perpetual_specialist_scope import plan, render, request

ACTUAL_R5_APPENDIX = (
    'Root新宏观原件独立已采：US10Y4.929;DXY101.88;SPX7580.07;VIX19.42;'
    'WRESBAL2893770millionUSD;DFII10 2.63%;T10YIE2.34%'
)


def policy(materials: dict[str, Any] | None = None) -> dict[str, Any]:
    req = request('macro_transmission', 'cross_asset_confirmation', 'usd_reserve_balances')
    result = plan(req, materials)
    return result['peer_input_policy']


def test_observed_r5_root_appendix_is_not_an_allowed_third_peer_source() -> None:
    assert 'Root新宏观原件独立已采' in ACTUAL_R5_APPENDIX
    result = policy()
    assert result['allowed_sources'] == [
        'both_completed_first_pass_originals', 'designated_frozen_opposite_group']
    assert result['forbidden_sources'] == [
        'root_new_acquisitions', 'reports_outside_two_first_pass_originals']
    assert result['root_new_acquisition_use'] == 'root_synthesis_only'


@pytest.mark.parametrize(('role', 'opposite'), [
    ('macro_liquidity', 'positioning_conditional'), ('positioning', 'macro_liquidity_context')])
def test_peer_policy_covers_both_original_children_and_the_exact_opposite(
    role: str, opposite: str,
) -> None:
    result = policy()
    assert result['recipients'] == ['macro_liquidity', 'positioning']
    assert result['opposite_material_keys'][role] == opposite
    assert result['reuse_actual_first_pass_sessions'] is True
    assert result['require_both_first_passes_terminal'] is True


def test_no_id_scalar_or_paraphrase_does_not_exempt_root_only_data() -> None:
    assert 'ev_' not in ACTUAL_R5_APPENDIX
    result = policy()
    assert result['forbidden_without_ids'] is True
    assert result['preserve_originals'] == [
        'refs', 'hashes', 'timestamps', 'first_pass_output_text']
    text = render(request('macro_transmission'))
    assert 'including no-ID scalar summaries or paraphrases' in text
    assert 'even when ROOT acquired them legally' in text
    assert 'Do not merge them into first-pass outputs or frozen groups' in text


def test_root_execution_instruction_repeats_peer_limit_before_the_plan() -> None:
    text = render(request('macro_transmission'))
    instruction, _ = text.split('MACRO_POSITIONING_DELEGATION=', 1)
    assert 'Before any peer send_message to either child, apply peer_input_policy' in instruction
    assert ('ROOT new acquisitions are for ROOT synthesis only, '
            'never specialist peer inputs') in instruction
    assert 'Do not append ROOT new acquisitions or outside third-party reports' in instruction
    assert ('only the two completed first-pass original outputs and the '
            'designated frozen opposite group') in instruction


def test_new_peer_policy_has_explicit_identity_without_changing_existing_plan_version() -> None:
    assert policy()['schema_version'] == 'specialist-peer-input-policy.v1'
    assert plan(request())['schema_version'] == 'native-macro-positioning-delegation.v2'


@pytest.mark.parametrize('only_key', ['macro_liquidity_context', 'positioning_conditional'])
def test_unavailable_opposite_never_authorizes_a_root_data_substitute(only_key: str) -> None:
    materials = {only_key: {'status': 'unavailable'}}
    result = policy(materials)
    assert 'root_new_acquisitions' in result['forbidden_sources']
    assert result['allowed_sources'] == policy()['allowed_sources']
    assert ('A missing material or remaining allowance is an explicit gap'
            in render(request(), materials))
