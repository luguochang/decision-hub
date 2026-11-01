"""Byte identities survive Python/JavaScript's different float JSON spellings."""

import hashlib
import json

from packages.kernel.decision_hub_kernel.application.perpetual_forecast_basis import forecast_basis
from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash


def test_optional_material_keeps_authenticated_canonical_bytes_and_values():
    probabilities = [{'outcome_id': key, 'value': value} for key, value in
                     [('up', '0.4'), ('neutral', '0.2'), ('down', '0.4')]]
    admission = {'ref': 'explicit-fixture-admission', 'hash': 'a'*64}
    window = dict(status='available', probabilities=probabilities, horizon_seconds=14400,
                  threshold_fraction='0.001', window_start='2026-01-01T00:00:00+00:00',
                  window_end='2026-04-01T00:00:00+00:00')
    materials = dict(context=dict(horizon='4h', instrument_id='okx:BTC-USDT-SWAP'),
        direction_base_rate=dict(status='available', window_90d=window,
            inst_id='BTC-USDT-SWAP', horizon_seconds=14400, threshold_fraction='0.001',
            as_of='2026-04-01T00:00:00+00:00'), direction_base_rate_ref=admission,
        direction_base_rate_path='/direction_base_rate',
        macro_liquidity_context={'explicit_synthetic_values': [1e-7, 2.0, -0.0]})
    reference = {'ref': 'fixture-material', 'hash': canonical_hash(materials)}
    market = {'direction_distribution': {'probabilities': probabilities,
                                         'as_of': '2026-04-01T00:00:00+00:00'}}
    target = dict(horizon='4h', duration_seconds=14400, threshold_fraction='0.001',
                  window_start='2026-04-01T00:00:00+00:00',
                  window_end='2026-04-01T04:00:00+00:00')
    before = canonical_hash(materials)
    result = forecast_basis(run_id='fixture', horizon='4h', materials=materials,
        materials_ref=reference,
        derivation=dict(admission_ref=admission, research_materials_ref=reference),
        target=target, market=market, model_ref={'ref': 'market', 'hash': canonical_hash(market)})
    assert result is not None
    raw = result['research_materials_json']
    assert hashlib.sha256(raw.encode('utf-8')).hexdigest() == reference['hash']
    assert json.loads(raw) == materials
    assert '1e-07' in raw and '2.0' in raw and '-0.0' in raw
    assert canonical_hash(materials) == before
