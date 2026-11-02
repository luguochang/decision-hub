"""Production prompt dispatches two independently scoped continuable research roles."""
import json

from tests.runtime.specialist_v3_fixtures import make_v3_materials
from tests.runtime.test_perpetual_research_content import FIXTURE, _profile, _request


def test_production_prompt_has_scoped_first_pass_and_cross_review_without_new_budget():
    profile = _profile()
    request = _request()
    materials = json.loads(FIXTURE.read_bytes())['options']['binding']
    materials['positioning_conditional'] = {'status': 'not_qualified'}
    materials['macro_liquidity_context'] = {'status': 'unavailable'}
    materials = make_v3_materials(request, materials)
    prompt = profile.build_perpetual_prompt(request, request.model_dump_json(), '{}', materials)
    assert 'MACRO_POSITIONING_DELEGATION=' in prompt
    plan = json.loads(prompt.split('MACRO_POSITIONING_DELEGATION=', 1)[1].split('\n', 1)[0])
    assert plan['tool'] == 'subagent'
    assert [row['role'] for row in plan['first_pass']] == ['macro_liquidity', 'positioning']
    assert plan['first_pass'][0]['material_keys'] == ['macro_liquidity_context']
    assert plan['first_pass'][1]['material_keys'] == ['positioning_conditional']
    assert 'root-cause' in plan['first_pass'][0]['brief']
    assert 'opposing-mechanism' in plan['first_pass'][1]['brief']
    assert plan['cross_review']['reuse_first_pass_sessions'] is True
    assert plan['cross_review']['before_synthesis'] is True
    assert plan['budget'] == request.execution_budget.model_dump(mode='json')
    assert 'Do not send the complete material block to either first-pass child' in prompt
    assert "positioning_conditional.status='qualified'" in prompt
    assert '10 percentage points' in prompt
    assert "positioning_conditional.status='not_qualified'" in prompt
    assert 'basis' in prompt and 'crowding' in prompt
