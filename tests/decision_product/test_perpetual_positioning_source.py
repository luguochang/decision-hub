"""Frozen positioning research inputs: synthetic originals, no network/model session."""
import hashlib
import importlib
import json
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

import pytest

from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
    PositioningRuntimeStore,
)
from tests.decision_product.test_perpetual_research_binding import AT

MODULE = 'packages.kernel.decision_hub_kernel.application.perpetual_positioning_source'
BASE = {'up': .25, 'neutral': .5, 'down': .25}


def api():
    return importlib.import_module(MODULE)


def admission():
    return dict(partition={'instrument_id': 'okx:BTC-USDT-SWAP'}, admitted_at=AT.isoformat(),
        context={'horizon': '4h'}, close_window={'thresholds': [
            {'horizon': '4h', 'fraction': '0.005'}]},
        direction_base_rate={'status': 'available', 'window_90d': {
            'status': 'available', 'probabilities': [
                {'outcome_id': key, 'value': str(value)} for key, value in BASE.items()]}})


@pytest.fixture
def inputs(tmp_path):
    root = tmp_path / 'runtime'
    row = dict(symbol='BTCUSDT', as_of=AT.isoformat(), features={'f3': 0.0},
        features_meta={'sample_count': {'f3': 80}, 'missing': []}, state='unknown',
        crowding={'long': .8, 'short': .4}, metrics=[], source_times={'binance': AT.isoformat()},
        input_sha256='a' * 64)
    PositioningRuntimeStore(root).save([row], as_of=AT)
    returns = [-.01] * 10 + [0.0] * 10 + [.01] * 20
    symbols = {'BTCUSDT': {'base_tail': [.1] * 4, 'parameters': {
        'features': ['f3'], 'min_cell': 30, 'k': 10, 'training_cutoff':
        (AT-timedelta(days=1)).isoformat(), 'cuts': {'f3': [-1, 1]}, 'cells': {
            '1': {'n': 40, 'returns': returns, 'tails': [4, 4, 2, 2]}}}}}
    raw = json.dumps(symbols, sort_keys=True, separators=(',', ':')).encode()
    model = dict(version='positioning-model.v1', horizon_seconds=14400,
        threshold_policy_id='perp-close-target-method.v1', dynamic_threshold=True,
        symbols=symbols, parameter_sha256=hashlib.sha256(raw).hexdigest(),
        qualification={'qualified': False, 'gates': {str(i): False for i in range(1, 6)}})
    model_path = tmp_path / 'model.json'
    model_path.write_text(json.dumps(model), encoding='utf-8')
    index = tmp_path / 'index.json'
    index.write_text(json.dumps({'model_path': str(model_path), 'model_sha256':
        hashlib.sha256(model_path.read_bytes()).hexdigest()}), encoding='utf-8')
    return root, row, model_path, index


def freeze(inputs, body=None):
    root, _, _, index = inputs
    return api().freeze_positioning(body or admission(), snapshot_root=root, model_index=index)


@pytest.mark.parametrize('qualified', [False, True])
def test_inference_uses_authenticated_target_and_exact_unqualified_fallback(inputs, qualified):
    _, _, path, index = inputs
    model = json.loads(path.read_bytes())
    model['qualification'] = {'qualified': qualified,
        'gates': {str(i): qualified for i in range(1, 6)}}
    path.write_text(json.dumps(model), encoding='utf-8')
    index.write_text(json.dumps({'model_path': str(path), 'model_sha256':
        hashlib.sha256(path.read_bytes()).hexdigest()}), encoding='utf-8')
    result = freeze(inputs)
    assert result['status'] == ('qualified' if qualified else 'not_qualified')
    assert result['threshold_fraction'] == '0.005'
    assert result['reference_probabilities'] == {'up': .45, 'neutral': .3, 'down': .25}
    assert result['probabilities'] == (result['reference_probabilities'] if qualified else BASE)
    assert result['features'] == {'f3': 0.0}
    assert result['crowding'] == {'long': .8, 'short': .4}
    api().verify_positioning(result, admission())


@pytest.mark.parametrize(('delta', 'reason'), [(901, 'positioning_snapshot_stale'),
                                             (-1, 'positioning_snapshot_future')])
def test_stale_and_future_snapshots_do_not_supply_conditional_signal(inputs, delta, reason):
    root, row, _, _ = inputs
    row['as_of'] = (AT-timedelta(seconds=delta)).isoformat()
    PositioningRuntimeStore(root).save([row], as_of=AT-timedelta(seconds=delta))
    result = freeze(inputs)
    assert (result['status'], result['reason']) == ('unavailable', reason)
    assert result['probabilities'] == BASE


def test_future_source_time_is_unknown_even_if_snapshot_timestamp_is_current(inputs):
    root, row, _, _ = inputs
    row['source_times']['binance'] = (AT+timedelta(seconds=1)).isoformat()
    PositioningRuntimeStore(root).save([row], as_of=AT)
    assert freeze(inputs)['reason'] == 'positioning_source_future'


@pytest.mark.parametrize('horizon', ['24h', '72h'])
def test_four_hour_model_is_never_reused_for_other_horizons(inputs, horizon):
    body = admission()
    body['context']['horizon'] = horizon
    body['close_window']['thresholds'][0]['horizon'] = horizon
    result = freeze(inputs, body)
    assert (result['status'], result['reason']) == ('unavailable', 'horizon_mismatch')


def test_missing_snapshot_is_optional_and_old_reports_keep_their_shape(tmp_path):
    body = admission()
    result = api().freeze_positioning(body, snapshot_root=tmp_path, model_index=tmp_path/'none')
    assert (result['status'], result['reason']) == ('unavailable', 'positioning_snapshot_missing')
    assert result['probabilities'] == BASE
    api().verify_positioning(result, body)


def test_old_report_uses_immutable_snapshot_and_model_not_latest_or_index(inputs):
    root, row, _, index = inputs
    result = freeze(inputs)
    row['features'] = {'f3': 2.0}
    PositioningRuntimeStore(root).save([row], as_of=AT+timedelta(minutes=5))
    index.write_text('{}', encoding='utf-8')
    api().verify_positioning(result, admission())
    assert result['features'] == {'f3': 0.0}


@pytest.mark.parametrize('target', ['snapshot', 'model', 'body', 'context'])
def test_frozen_material_source_model_and_context_tampering_are_rejected(inputs, target):
    result, body = freeze(inputs), admission()
    if target in ('snapshot', 'model'):
        path = Path(result['provenance'][target]['path'])
        path.write_bytes(path.read_bytes()+b' ')
    elif target == 'body':
        result['probabilities']['up'] = .99
    else:
        body['close_window']['thresholds'][0]['fraction'] = '0.006'
    with pytest.raises(ValueError):
        api().verify_positioning(result, body)


def test_projection_preserves_display_values_and_strips_internal_proof(inputs):
    result = freeze(inputs)
    projection = api().positioning_projection(result)
    assert set(projection) == {'status', 'model_version', 'probabilities', 'tail', 'crowding',
        'state', 'as_of', 'input_sha256', 'reference_probabilities', 'features', 'reason'}
    assert projection['probabilities'] == BASE
    assert 'conditional_reference' in result
    for invalid in ({'up': float('nan'), 'neutral': .5, 'down': .5},
                    {'up': -.1, 'neutral': .6, 'down': .5},
                    {'up': .2, 'neutral': .2, 'down': .2}):
        broken = deepcopy(result)
        broken['probabilities'] = invalid
        with pytest.raises(ValueError):
            api().positioning_projection(broken)
