"""Small synthetic replay of the real prepare-to-commit clock advance, no Run changes."""
from copy import deepcopy
from datetime import timedelta

import pytest

from packages.kernel.decision_hub_kernel.application.perpetual_macro_context import (
    verify_macro_context,
)
from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash
from tests.decision_product.test_perpetual_positioning_source import admission, api, freeze
from tests.decision_product.test_perpetual_positioning_source import inputs as inputs
from tests.decision_product.test_perpetual_research_binding import AT


def macro():
    body = dict(schema_version='perpetual-macro-context.v1', as_of=AT.isoformat(),
        macro_liquidity={'as_of': AT.isoformat(), 'metrics': [
            {'value': None, 'available_at': (AT-timedelta(days=1)).isoformat()}]},
        series_known_at={'WALCL': (AT-timedelta(seconds=1)).isoformat()},
        event_catalog={'schema_version': 'perpetual-research-event-calendar.v1',
            'known_at': [(AT-timedelta(minutes=1)).isoformat()], 'expectations': []},
        event_sources={'catalog': {'known_at': (AT-timedelta(days=1)).isoformat()}})
    return sealed(body)


def sealed(body):
    body['material_sha256'] = canonical_hash({
        key: value for key, value in body.items() if key != 'material_sha256'})
    return body


@pytest.mark.parametrize('delay', [timedelta(microseconds=1), timedelta(seconds=19.117755),
                                  timedelta(seconds=119)])
def test_prepared_material_hash_and_cutoff_survive_later_admission(inputs, delay):
    body, positioning, liquidity = admission(), freeze(inputs), macro()
    originals = deepcopy((positioning, liquidity))
    body['admitted_at'] = (AT+delay).isoformat()
    api().verify_positioning(positioning, body)
    verify_macro_context(liquidity, AT+delay)
    assert (positioning, liquidity) == originals
    assert positioning['context']['cutoff'] == AT.isoformat()


def test_admission_cannot_precede_the_frozen_prepare_cutoff(inputs):
    body = admission()
    positioning = freeze(inputs)
    body['admitted_at'] = (AT-timedelta(microseconds=1)).isoformat()
    with pytest.raises(ValueError):
        api().verify_positioning(positioning, body)
    with pytest.raises(ValueError):
        verify_macro_context(macro(), AT-timedelta(microseconds=1))


@pytest.mark.parametrize('field', ['close_window', 'direction_base_rate'])
def test_later_admission_does_not_make_post_prepare_target_inputs_visible(inputs, field):
    body = admission()
    positioning = freeze(inputs)
    body['admitted_at'] = (AT+timedelta(seconds=20)).isoformat()
    body[field]['as_of'] = (AT+timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError):
        api().verify_positioning(positioning, body)


@pytest.mark.parametrize('field', ['download', 'event', 'release', 'catalog'])
def test_macro_inputs_known_after_prepare_remain_future_despite_later_admission(field):
    body = macro()
    future = (AT+timedelta(seconds=1)).isoformat()
    if field == 'download':
        body['series_known_at']['WALCL'] = future
    elif field == 'event':
        body['event_catalog']['known_at'][0] = future
    elif field == 'release':
        body['macro_liquidity']['metrics'][0]['available_at'] = future
    else:
        body['event_sources']['catalog']['known_at'] = future
    with pytest.raises(ValueError):
        verify_macro_context(sealed(body), AT+timedelta(seconds=20))


@pytest.mark.parametrize(('seconds_old', 'reason'), [(901, 'positioning_snapshot_stale'),
                                                    (-1, 'positioning_snapshot_future')])
def test_late_commit_never_promotes_stale_or_future_at_prepare_to_qualified(
    inputs, seconds_old, reason,
):
    from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
        PositioningRuntimeStore,
    )
    root, row, _, _ = inputs
    row['as_of'] = (AT-timedelta(seconds=seconds_old)).isoformat()
    PositioningRuntimeStore(root).save([row], as_of=AT-timedelta(seconds=seconds_old))
    body = admission()
    positioning = freeze(inputs)
    body['admitted_at'] = (AT+timedelta(seconds=20)).isoformat()
    api().verify_positioning(positioning, body)
    assert (positioning['status'], positioning['reason']) == ('unavailable', reason)
    changed = deepcopy(positioning)
    changed['status'] = 'qualified'
    with pytest.raises(ValueError):
        api().verify_positioning(sealed(changed), body)
