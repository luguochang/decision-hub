"""Finite instruction contract; no promise of shorter native output or tool dispatch."""
from tests.runtime.test_perpetual_specialist_scope import render, request


def instructions() -> str:
    return render(request('macro_transmission')).split('MACRO_POSITIONING_DELEGATION=', 1)[0]


def test_complete_concise_draft_instruction_is_near_root_execution() -> None:
    text = instructions()
    assert 'CONCISE_DRAFT_AUTHORING=complete.v1' in text
    assert 'keep each complete draft concise' in text
    assert 'Use short statements instead of repeating long report prose' in text


def test_local_id_reuse_is_limited_to_identical_semantics() -> None:
    text = instructions()
    assert 'Reuse a local_id reference only for an identical local assumption' in text
    assert 'role, semantics, conditions and evidence' in text
    assert 'Do not merge distinct assumptions' in text


def test_server_refs_do_not_remove_mandatory_original_bodies_elsewhere() -> None:
    text = instructions()
    assert 'Use existing authenticated server ref/hash in draft reference fields' in text
    assert 'do not copy original bodies into draft prose' in text
    assert 'Preserve bodies required by other schemas' in text
    assert 'every required field and required ref occurrence' in text


def test_concision_keeps_all_financial_semantics_and_observed_facts() -> None:
    text = instructions()
    assert 'Do not recast observed facts as assumptions' in text
    assert 'all causal conditions, evidence/data, roles, unknowns' in text
    assert 'invalidation and validity times' in text


def test_direct_prepare_is_per_attempt_and_keeps_existing_revision_and_budget() -> None:
    text = instructions()
    assert 'For each complete draft attempt, issue one direct' in text
    assert 'decision_hub_synthesis_submit(action=prepare)' in text
    assert 'without surrounding long narration' in text
    assert 'existing revision/review/finalize sequence' in text
    assert 'original output limit, reasoning setting, tool permissions' in text
    assert 'aggregate budget and deadline' in text
