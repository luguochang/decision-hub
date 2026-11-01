"""Actual signed admission/material/catalog and projection consumers."""
import json
from copy import deepcopy
from datetime import timedelta

import pytest

from tests.decision_product.test_okx_perpetual_original import (
    persisted_original as persisted_original,
)
from tests.decision_product.test_perpetual_positioning_source import (
    admission,
    api,
    freeze,
)
from tests.decision_product.test_perpetual_positioning_source import (
    inputs as inputs,
)
from tests.decision_product.test_perpetual_research_binding import (
    AT,
    factory_for,
)
from tests.decision_product.test_perpetual_research_binding import (
    binding_case as binding_case,
)


def test_signed_entry_freezes_new_optional_material_and_original_reference(
    binding_case, inputs, monkeypatch, tmp_path,
):
    from packages.kernel.decision_hub_kernel.application import perpetual_positioning_source as src
    from packages.kernel.decision_hub_kernel.application.perpetual_research_binding import (
        _authenticate_admission,
        read_perpetual_admission_identity_in_session,
        read_perpetual_research_materials_in_session,
    )
    from tests.decision_product.test_perpetual_research_entry import BASE, client_for, command

    original = src.freeze_positioning
    monkeypatch.setattr(src, 'freeze_positioning', lambda value: original(
        value, snapshot_root=inputs[0], model_index=inputs[3]))
    client, _, _ = client_for(binding_case)
    command_body = command(binding_case)
    reply = client.post(BASE+'/research', json=command_body,
        headers={'Idempotency-Key': command_body['request_id']})
    assert reply.status_code == 200, reply.text
    binding_case['run_id'] = reply.json()['run_id']
    from packages.kernel.decision_hub_kernel.persistence.db import RunRecord

    with binding_case['db'].session() as session:
        binding_case['event_id'] = session.get(RunRecord, binding_case['run_id']).event_id
        saved, reference = read_perpetual_admission_identity_in_session(
            session, binding_case['run_id'])
        assert saved['positioning_conditional']['status'] == 'unavailable'
        assert saved['positioning_conditional']['reason'] == 'direction_base_rate_unavailable'
        assert 'macro_liquidity_context' in saved
        changed = deepcopy(saved)
        changed['positioning_conditional']['state'] = 'A'
        with pytest.raises(ValueError):
            _authenticate_admission(session, changed, purpose='frozen_read')
    factory, _ = factory_for(binding_case, tmp_path/'pack')
    request = factory.build(binding_case['event_id'], binding_case['run_id'])
    with binding_case['db'].session() as session:
        materials = read_perpetual_research_materials_in_session(session, request)
    assert materials['positioning_conditional_ref'] == reference
    assert materials['positioning_conditional_path'] == '/positioning_conditional'
    row = next(row for row in materials['review_originals']['originals']
               if row['role'] == 'positioning_conditional')
    body = json.loads(row['body_json'])
    assert body['positioning_conditional'] == materials['positioning_conditional']
    assert body['parent_ref'] == reference
    assert row['original_ref'] == reference


def test_analysis_adds_sanitized_positioning_only_when_new_material_exists(inputs, case):
    query, _, body, _, _, _ = case
    assert 'positioning' not in query.read('owner', 'r')
    body['positioning_conditional'] = freeze(inputs)
    result = query.read('owner', 'r')
    assert result['positioning'] == api().positioning_projection(body['positioning_conditional'])
    assert 'provenance' not in result['positioning']


from tests.decision_product.test_perpetual_analysis import case as case  # noqa: E402


@pytest.mark.parametrize('status', ['qualified', 'not_qualified', 'unavailable'])
def test_material_wrapper_can_be_cited_and_rejects_parent_substitution(
    inputs, binding_case, tmp_path, status,
):
    from packages.kernel.decision_hub_kernel.application.perpetual_research_binding import (
        read_perpetual_research_materials_in_session,
    )
    from packages.kernel.decision_hub_kernel.application.perpetual_review_materials import (
        build_review_originals,
        validate_catalog,
    )
    factory, _ = factory_for(binding_case, tmp_path/'pack')
    request = factory.build(binding_case['event_id'], binding_case['run_id'])
    with binding_case['db'].session() as session:
        materials = read_perpetual_research_materials_in_session(session, request)
    materials['positioning_conditional'] = freeze(inputs)
    if status == 'qualified':
        model_path, index = inputs[2:]
        model = json.loads(model_path.read_bytes())
        model['qualification'] = {'qualified': True,
            'gates': {str(i): True for i in range(1, 6)}}
        model_path.write_text(json.dumps(model), encoding='utf-8')
        import hashlib
        index.write_text(json.dumps({'model_path': str(model_path), 'model_sha256':
            hashlib.sha256(model_path.read_bytes()).hexdigest()}), encoding='utf-8')
        materials['positioning_conditional'] = freeze(inputs)
    elif status == 'unavailable':
        body = admission()
        body['direction_base_rate'] = {'status': 'unavailable'}
        materials['positioning_conditional'] = freeze(inputs, body)
    assert materials['positioning_conditional']['status'] == status
    materials['positioning_conditional_ref'] = {'ref': 'admission', 'hash': 'b'*64}
    catalog = build_review_originals(request, materials, as_of=AT)
    validate_catalog(catalog)
    row = next(row for row in catalog['originals'] if row['role'] == 'positioning_conditional')
    wrapped = json.loads(row['body_json'])
    assert wrapped['child_path'] == '/positioning_conditional'
    from packages.kernel.decision_hub_kernel.application.research_publication_binding import (
        observation_json,
        observation_sha,
    )
    wrapped['parent_ref']['hash'] = 'c'*64
    row['body_json'] = observation_json(wrapped)
    row['source_ref']['hash'] = observation_sha(wrapped)
    with pytest.raises(ValueError):
        validate_catalog(catalog)


def test_frozen_positioning_reaches_actual_forecast_basis_without_replacing_final_model(
    binding_case, monkeypatch, tmp_path, inputs,
):
    from packages.kernel.decision_hub_kernel.application.perpetual_base_rate_source import (
        read_direction_base_rate_in_session,
    )
    from packages.kernel.decision_hub_kernel.application.perpetual_research_binding import (
        PerpetualResearchBindingService,
    )
    from tests.decision_product.test_perpetual_advice_query import current, persisted_publication
    from tests.decision_product.test_perpetual_base_rate_source import hourly_pages

    case = binding_case
    ids = hourly_pages((case['db'], case['archive'], case['source'], None))
    prepare = PerpetualResearchBindingService.prepare_admission_body_in_session

    def with_conditioning(self, session, **kwargs):
        body = prepare(self, session, **kwargs)
        body['direction_base_rate'] = read_direction_base_rate_in_session(
            session, case['archive'], inst_id='BTC-USDT-SWAP', capture_ids=ids, as_of=AT,
            threshold_fraction=body['candidate_target']['threshold_fraction'],
            horizon_seconds=14400)
        body['positioning_conditional'] = freeze(inputs, body)
        return body

    monkeypatch.setattr(PerpetualResearchBindingService, 'prepare_admission_body_in_session',
                        with_conditioning)
    persisted_publication(case)
    advice = current(case, now=AT + timedelta(seconds=40))
    basis = advice['forecast_basis']
    assert basis['positioning']['status'] == 'not_qualified'
    assert basis['model_probabilities'] == advice['market_distribution'][
        'direction_distribution']['probabilities']
    assert 'provenance' not in basis['positioning']
    assert basis['positioning']['probabilities'] == {
        row['outcome_id']: float(row['value']) for row in basis['baseline_probabilities']}
    tmp_path.joinpath('authenticated-forecast-basis.json').write_text(
        json.dumps(basis, ensure_ascii=False), encoding='utf-8')
    tmp_path.joinpath('authenticated-advice-view.json').write_text(
        json.dumps(advice, ensure_ascii=False), encoding='utf-8')


def test_actual_prepare_commit_keeps_frozen_cutoffs_with_a_moving_clock(
    binding_case, monkeypatch, tmp_path,
):
    from packages.kernel.decision_hub_kernel.application.perpetual_close_source import (
        CollectedPerpetualCloseWindow,
    )
    from packages.kernel.decision_hub_kernel.application.perpetual_research_binding import (
        _authenticate_admission,
        read_perpetual_admission_identity_in_session,
    )
    from packages.kernel.decision_hub_kernel.application.perpetual_research_inputs import (
        prepared_admission_body,
    )
    from tests.decision_product.test_okx_perpetual_original import NOW
    from tests.decision_product.test_perpetual_research_binding import OWNER
    from tests.decision_product.test_perpetual_research_entry import client_for, command

    clock = [AT]
    monkeypatch.setenv('DECISION_HUB_POSITIONING_ROOT', str(tmp_path/'missing-runtime'))
    _, service, _ = client_for(binding_case, clock=lambda: clock[0])
    intent = command(binding_case)
    issued = service.prepare(OWNER, intent, CollectedPerpetualCloseWindow(
        binding_case['ids'], NOW, AT))
    before = deepcopy(prepared_admission_body(issued.inputs.value))
    clock[0] = AT+timedelta(seconds=20)
    receipt = service.commit(OWNER, intent, issued)
    with binding_case['db'].session() as session:
        saved, _ = read_perpetual_admission_identity_in_session(session, receipt.run_id)
        assert saved['admitted_at'] != before['admitted_at']
        assert saved['admitted_at'] == clock[0].isoformat(
            timespec='microseconds').replace('+00:00', 'Z')
        for role in ('positioning_conditional', 'macro_liquidity_context'):
            assert saved[role] == before[role]
        _authenticate_admission(session, saved, purpose='frozen_read')
