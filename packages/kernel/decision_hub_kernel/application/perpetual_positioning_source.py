"""Read-only frozen snapshot inference for one authenticated perpetual target."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..ports.market_path import aware_utc, canonical_hash
from .positioning_features import PositioningFeaturesV1
from .positioning_probability import load_model, predict_positioning

INDEX = Path(__file__).resolve().parents[4] / 'packs/positioning/model.v1.json'
TAILS = ('up_3pct', 'down_3pct', 'up_5pct', 'down_5pct')
DISPLAY = ('status', 'model_version', 'probabilities', 'tail', 'crowding', 'state', 'as_of',
           'input_sha256', 'reference_probabilities', 'features', 'reason',
           'feature_semantics', 'live_observation')


def _time(value: str) -> datetime:
    return aware_utc(datetime.fromisoformat(value))


def _vector(value: Any, *, partial: bool = False) -> None:
    if value is None:
        return
    keys = set(TAILS) if partial else {'up', 'neutral', 'down'}
    if not isinstance(value, dict) or set(value) != keys or any(
        (number is None and not partial) or (number is not None and (
            isinstance(number, bool) or not isinstance(number, (float, int))
            or not math.isfinite(number) or not 0 <= number <= 1))
        for number in value.values()
    ) or (not partial and abs(sum(value.values()) - 1) > 1e-8):
        raise ValueError('perpetual_positioning_probabilities_invalid')


def positioning_projection(original: dict[str, Any]) -> dict[str, Any]:
    """The product view excludes proof/model parameters and retains only typed values."""
    value = {key: original[key] for key in DISPLAY if key in original}
    if value['status'] not in ('qualified', 'not_qualified', 'unavailable'):
        raise ValueError('perpetual_positioning_status_invalid')
    _time(value['as_of'])
    if not re.fullmatch('[0-9a-f]{64}', value['input_sha256']):
        raise ValueError('perpetual_positioning_input_hash_invalid')
    for key in ('probabilities', 'reference_probabilities'):
        _vector(value.get(key))
    _vector(value['tail'], partial=True)
    crowding = value['crowding']
    if not isinstance(crowding, dict) or set(crowding) != {'long', 'short'} or any(
        number is not None and (isinstance(number, bool) or not isinstance(number, (int, float))
            or not math.isfinite(number) or not 0 <= number <= 1) for number in crowding.values()
    ):
        raise ValueError('perpetual_positioning_crowding_invalid')
    if not isinstance(value['state'], str) or (
        value['model_version'] is not None and not isinstance(value['model_version'], str)
    ) or any(number is not None and not isinstance(number, (int, float, str))
             or isinstance(number, bool) or isinstance(number, (int, float))
             and not math.isfinite(number) for number in value.get('features', {}).values()):
        raise ValueError('perpetual_positioning_features_invalid')
    return value


def _context(admission: dict[str, Any], *, cutoff: str | None = None) -> dict[str, Any]:
    horizon = admission['context']['horizon']
    threshold = next(row['fraction'] for row in admission['close_window']['thresholds']
                     if row['horizon'] == horizon)
    baseline = admission.get('direction_base_rate', {})
    window = baseline.get('window_90d', {})
    base = {row['outcome_id']: float(row['value']) for row in window['probabilities']} if (
        baseline.get('status') == window.get('status') == 'available') else None
    _vector(base)
    return dict(symbol=admission['partition']['instrument_id'].removeprefix('okx:').split('-')[0]
                + 'USDT', horizon=horizon, threshold_fraction=threshold,
                cutoff=admission['admitted_at'] if cutoff is None else cutoff,
                base_probabilities=base)


def _ref(path: Path, digest: str | None = None) -> dict[str, str]:
    return dict(path=str(path.resolve()),
                sha256=digest or hashlib.sha256(path.read_bytes()).hexdigest())


def _read(reference: dict[str, str]) -> dict[str, Any]:
    raw = Path(reference['path']).read_bytes()
    if hashlib.sha256(raw).hexdigest() != reference['sha256']:
        raise ValueError('perpetual_positioning_original_hash_mismatch')
    body: dict[str, Any] = json.loads(raw)
    return body


def _empty(context: dict[str, Any], provenance: dict[str, Any], reason: str) -> dict[str, Any]:
    return dict(schema_version='perpetual-positioning-original.v1', status='unavailable',
        model_version=None, probabilities=context['base_probabilities'],
        reference_probabilities=None,
        tail=dict.fromkeys(TAILS), crowding={'long': None, 'short': None}, state='unknown',
        features={}, as_of=context['cutoff'], input_sha256=canonical_hash(context), reason=reason,
        threshold_fraction=context['threshold_fraction'], context=context, provenance=provenance)


def _snapshot_row(provenance: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    snapshot = _read(provenance['snapshot'])
    if snapshot.get('schema_version') not in ('positioning-runtime.v1', 'positioning-runtime.v2'):
        raise ValueError('positioning_snapshot_schema_invalid')
    cutoff = _time(context['cutoff'])
    if _time(snapshot['as_of']) > cutoff:
        raise ValueError('positioning_snapshot_future')
    rows = [row for row in snapshot['instruments'] if row['symbol'] == context['symbol']]
    if len(rows) != 1:
        raise ValueError('positioning_symbol_missing')
    row = rows[0]
    timestamp = _time(row['as_of'])
    if timestamp > cutoff:
        raise ValueError('positioning_snapshot_future')
    if (cutoff - timestamp).total_seconds() > 900:
        raise ValueError('positioning_snapshot_stale')
    times = [*row.get('source_times', {}).values()]
    times += [item.get(key) for item in row.get('metrics', [])
              for key in ('period_end', 'fetched_at')]
    if any(_time(value) > cutoff for value in times if value is not None):
        raise ValueError('positioning_source_future')
    if not re.fullmatch('[0-9a-f]{64}', row['input_sha256']):
        raise ValueError('positioning_feature_input_hash_invalid')
    if row.get('input_ref'):
        _read(dict(path=row['input_ref'], sha256=row['input_sha256']))
    if snapshot['schema_version'] == 'positioning-runtime.v2':
        from .perpetual_positioning_full_source import verify_live_observation

        verify_live_observation(row['live_observation'], cutoff=cutoff, symbol=row['symbol'])
    elif 'live_observation' in row:
        raise ValueError('positioning_snapshot_full_version_mismatch')
    return row


def _calculate(context: dict[str, Any], provenance: dict[str, Any]) -> dict[str, Any]:
    body = _empty(context, provenance, 'positioning_snapshot_missing')
    if not provenance.get('snapshot'):
        return body
    try:
        row = _snapshot_row(provenance, context)
        if 'live_observation' in row:
            body.update(schema_version='perpetual-positioning-original.v2',
                        feature_semantics='binance-research-proxy.v1',
                        live_observation=row['live_observation'])
        if context['horizon'] != '4h':
            raise ValueError('horizon_mismatch')
        if context['base_probabilities'] is None:
            raise ValueError('direction_base_rate_unavailable')
        meta = row.get('features_meta')
        if not isinstance(meta, dict) or not isinstance(meta.get('sample_count'), dict) or (
            not isinstance(meta.get('missing'), list)):
            raise ValueError('positioning_feature_metadata_missing')
        if any(isinstance(count, bool) or not isinstance(count, int) or count < 0
               for count in meta['sample_count'].values()):
            raise ValueError('positioning_feature_metadata_invalid')
        if not provenance.get('model'):
            raise ValueError('positioning_model_unavailable')
        model_ref = provenance['model']
        model = load_model(Path(model_ref['path']), expected_sha256=model_ref['sha256'])
        features = PositioningFeaturesV1(_time(row['as_of']), row['features'],
            row['crowding']['long'], row['crowding']['short'], row['state'],
            meta['sample_count'], tuple(meta['missing']))
        prediction = predict_positioning(model, features, symbol=context['symbol'],
            base_probabilities=context['base_probabilities'],
            threshold_fraction=float(context['threshold_fraction']), horizon_seconds=14400)
        body.update(prediction, features=features.values, features_meta=meta,
                    feature_input_sha256=row['input_sha256'])
    except (ValueError, KeyError, TypeError) as error:
        if 'hash_mismatch' in str(error) or 'sha256_mismatch' in str(error):
            raise
        body['reason'] = (str(error) if isinstance(error, ValueError)
                          else 'positioning_snapshot_invalid')
    return body


def freeze_positioning(admission: dict[str, Any], *, snapshot_root: Path | None = None,
                       model_index: Path = INDEX) -> dict[str, Any]:
    """No SQL writes, public HTTP, training, or reuse of monitor probabilities."""
    root = snapshot_root or Path(os.getenv('DECISION_HUB_POSITIONING_ROOT',
                                         'D:/DH-positioning-runtime'))
    context, provenance = _context(admission), {}
    try:
        pointer = root / 'latest.json'
        if pointer.exists():
            identity = json.loads(pointer.read_bytes())
            name = identity['file']
            if Path(name).name != name or not name.endswith('.json'):
                raise ValueError('positioning_snapshot_path_invalid')
            provenance['snapshot'] = _ref(root / name, identity['sha256'])
            if model_index.exists():
                index = json.loads(model_index.read_bytes())
                provenance['model'] = _ref(Path(index['model_path']), index['model_sha256'])
        body = _calculate(context, provenance)
    except (OSError, ValueError, KeyError, TypeError) as error:
        body = _empty(context, {}, 'positioning_original_unavailable:'+type(error).__name__)
    body['material_sha256'] = canonical_hash(body)
    positioning_projection(body)
    return body


def verify_positioning(original: dict[str, Any], admission: dict[str, Any]) -> None:
    """Verify frozen identities only; advancing current pointer/index cannot alter history."""
    body = {key: value for key, value in original.items() if key != 'material_sha256'}
    # Commit advances admitted_at; the hash-bound preparation cutoff remains immutable.
    cutoff = body['context']['cutoff']
    times = [body['as_of'], *(admission.get(role, {})['as_of']
        for role in ('close_window', 'direction_base_rate')
        if admission.get(role, {}).get('as_of') is not None)]
    if (canonical_hash(body) != original['material_sha256']
            or body['context'] != _context(admission, cutoff=cutoff)
            or _time(cutoff) > _time(admission['admitted_at'])
            or any(_time(value) > _time(cutoff) for value in times)):
        raise ValueError('perpetual_positioning_binding_mismatch')
    for reference in body['provenance'].values():
        _read(reference)
    calculated = _calculate(body['context'], body['provenance']) if body['provenance'] else body
    if calculated != body:
        raise ValueError('perpetual_positioning_original_changed')
    positioning_projection(body)
