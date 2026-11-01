"""Research calendar keeps factual coverage while avoiding UI card repetition."""
import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from packages.kernel.decision_hub_kernel.application.perpetual_macro_context import (
    freeze_macro_context,
    verify_macro_context,
)
from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash

AT = datetime(2026, 11, 6, tzinfo=UTC)


@pytest.fixture
def calendar_files(tmp_path):
    families = ['cpi', *(f'family_{i}' for i in range(18))]
    catalog = [{'family': family, 'title': family, 'publisher': 'official fixture',
        'frequency': 'monthly', 'beijing_time': 'known exact UTC in event rows',
        'requested_grade': 'S', 'source_url': 'https://www.bls.gov/schedule/'}
        for family in families]
    path = tmp_path/'catalog.yaml'
    path.write_text(yaml.safe_dump({'schema_version': 'event-catalog.v1', 'catalog': catalog}),
                    encoding='utf-8')
    events = [{'event_key': f'event:{i}', 'family': families[i % 19], 'phase': 'release',
        'scheduled_at': (AT+timedelta(days=i+1)).isoformat(),
        'known_at': (AT-timedelta(minutes=1)).isoformat(),
        'source_url': 'https://www.bls.gov/schedule/', 'gaps': ['official_clock_known']}
        for i in range(64)]
    events[0]['consensus'] = {'value': 54.7, 'source_url': 'https://example.com/public-consensus',
                             'known_at': (AT-timedelta(seconds=30)).isoformat()}
    measurement = {'known_at': (AT-timedelta(hours=1)).isoformat(), 'measured_grade': 'A',
        'measured_vol_ratio': 1.44, 'sample_count': 36, 'average_btc_impact': .02,
        'coverage': {'status': 'measured', 'used': 36}}
    material = {'events': events, 'measurements': {family: measurement for family in families}}
    material_path = tmp_path/'events.json'
    material_path.write_text(json.dumps(material), encoding='utf-8')
    return tmp_path, path, material_path, events, measurement


def freeze(files):
    root, catalog, material, _, _ = files
    return freeze_macro_context(AT, macro_root=root/'missing-macro',
                                catalog_path=catalog, events_path=material)


def table(calendar, key):
    return [dict(zip(calendar[key+'_columns'], row, strict=True)) for row in calendar[key]]


def test_compact_research_calendar_retains_every_source_event_and_measured_family(calendar_files):
    result = freeze(calendar_files)
    calendar = result['event_catalog']
    assert calendar['schema_version'] == 'perpetual-research-event-calendar.v1'
    events, catalog = table(calendar, 'events'), table(calendar, 'catalog')
    assert len(events) == 64 and len(catalog) == 19
    for row, original in zip(events, calendar_files[3], strict=True):
        assert row['event_key'] == original['event_key']
        assert row['scheduled_at'] == original['scheduled_at']
        assert row['family'] == original['family']
        assert calendar['known_at'][row['known_at_index']] == original['known_at']
        assert calendar['source_urls'][row['source_url_index']] == original['source_url']
        assert row['gaps'] == ['official_clock_known']
    for row in catalog:
        assert (row['measured_grade'], row['measured_vol_ratio'], row['sample_count']) == (
            'A', 1.44, 36)
        assert row['coverage'] == {'status': 'measured', 'used': 36}
        assert calendar['known_at'][row['measurement_known_at_index']] == (
            AT-timedelta(hours=1)).isoformat()
    assert calendar['expectations'] == [{'event_key': 'event:0', 'consensus_value': 54.7,
        'consensus_source_url': 'https://example.com/public-consensus',
        'consensus_known_at': (AT-timedelta(seconds=30)).isoformat(),
        'consensus_status': 'public_consensus'}]
    assert calendar['expectation_default'] == 'expected_unknown'
    assert calendar['conditional_scenarios'] == []
    assert result['event_sources']['events']['sha256'] == hashlib.sha256(
        calendar_files[2].read_bytes()).hexdigest()
    verify_macro_context(result, AT)


def test_compact_clock_tampering_is_rejected_and_old_full_dashboard_still_reads(calendar_files):
    result = freeze(calendar_files)
    broken = deepcopy(result)
    broken['event_catalog']['known_at'][0] = (AT+timedelta(seconds=1)).isoformat()
    broken['material_sha256'] = canonical_hash({
        key: value for key, value in broken.items() if key != 'material_sha256'})
    with pytest.raises(ValueError):
        verify_macro_context(broken, AT)
    from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
        event_dashboard,
    )
    from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import (
        load_catalog,
    )

    # Historical full body remains frozen as-is; only new admissions use the compact shape.
    original = json.loads(calendar_files[2].read_bytes())
    result['event_catalog'] = event_dashboard(load_catalog(calendar_files[1]), original, AT)
    result['material_sha256'] = canonical_hash({
        key: value for key, value in result.items() if key != 'material_sha256'})
    verify_macro_context(result, AT)


def test_nonempty_reference_scenarios_keep_probabilities_and_honest_unknown_expectations(
    calendar_files,
):
    path = calendar_files[2]
    material = json.loads(path.read_bytes())
    material['surprise_history'] = [{'event_key': f'history:{i}', 'family': 'cpi',
        'known_at': (AT-timedelta(days=1)).isoformat(),
        'scheduled_at': (AT-timedelta(days=i+10)).isoformat(),
        'consensus_known_at': (AT-timedelta(days=i+11)).isoformat(),
        'source_url': 'https://www.bls.gov/',
        'consensus_source_url': 'https://example.com/public-consensus',
        'threshold_policy_id': 'perp-close-target-method.v1', 'threshold_fraction': .01,
        'btc_4h_simple_return': .02, 'actual_value': 55, 'expected_value': 54,
        'surprise_tolerance': .1} for i in range(12)]
    path.write_text(json.dumps(material), encoding='utf-8')
    result = freeze(calendar_files)
    scenarios = result['event_catalog']['conditional_scenarios']
    known = next(row for row in scenarios if row['event_key'] == 'event:0')['scenarios']
    assert known == [{'scenario': 'above', 'sample_count': 12,
                      'probabilities': {'up': 1.0, 'neutral': 0.0, 'down': 0.0}}]
    unknown = next(row for row in scenarios if row['event_key'] == 'event:19')['scenarios']
    assert unknown == [{'scenario': 'above', 'sample_count': 12, 'probabilities': None}]
    broken = deepcopy(result)
    broken['event_catalog']['expectations'][0]['consensus_known_at'] = (
        AT+timedelta(seconds=1)).isoformat()
    broken['material_sha256'] = canonical_hash({
        key: value for key, value in broken.items() if key != 'material_sha256'})
    with pytest.raises(ValueError):
        verify_macro_context(broken, AT)
