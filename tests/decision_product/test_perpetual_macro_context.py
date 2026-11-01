"""Publication visibility and current-vintage disclosure in frozen macro research."""
import hashlib
import importlib
import json
from datetime import UTC, datetime

import pytest

from packages.provider_adapters.macro_market.macro_history import (
    RULES_PATH,
    available_at,
    load_release_rules,
)


def api():
    return importlib.import_module(
        'packages.kernel.decision_hub_kernel.application.perpetual_macro_context')


@pytest.fixture
def macro_files(tmp_path):
    root = tmp_path/'macro'
    (root/'raw').mkdir(parents=True)
    rules = load_release_rules()
    release = available_at('WALCL', datetime(2026, 11, 4).date(), rules)
    payload = ('observation_date,value,available_at\n2026-11-04,6500000,'
               + release.isoformat()+'\n').encode()
    (root/'WALCL.csv').write_bytes(payload)
    (root/'raw/WALCL.csv').write_bytes(b'official WALCL CSV fixture')
    manifest = {'schema_version': 'macro-history.v1', 'rules_sha256':
        hashlib.sha256(RULES_PATH.read_bytes()).hexdigest(), 'series': {'WALCL': {
            'status': 'ok', 'source_unit': rules['series']['WALCL']['source_unit'],
            'sha256': hashlib.sha256(payload).hexdigest(), 'raw_sha256':
            hashlib.sha256((root/'raw/WALCL.csv').read_bytes()).hexdigest(),
            'row_count': 1, 'missing_count': 0, 'downloaded_at':
            '2026-11-05T23:00:00+00:00'}}}
    (root/'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    catalog = tmp_path/'catalog.yaml'
    catalog.write_text('schema_version: event-catalog.v1\ncatalog: []\n', encoding='utf-8')
    return root, catalog


def test_current_macro_material_excludes_not_yet_known_data_and_discloses_revisions(macro_files):
    root, catalog = macro_files
    early = datetime(2026, 11, 5, 20, tzinfo=UTC)
    result = api().freeze_macro_context(early, macro_root=root, catalog_path=catalog)
    assert result['macro_liquidity']['vintage_status'] == 'current_visible_not_historical_vintage'
    assert result['macro_liquidity']['metrics'][0]['value'] is None
    assert result['gaps']['WALCL'] == 'macro_source_not_known_at_cutoff'
    assert all(row['value'] is None for row in result['macro_liquidity']['metrics'])
    late = datetime(2026, 11, 6, tzinfo=UTC)
    later = api().freeze_macro_context(late, macro_root=root, catalog_path=catalog)
    assert later['series_known_at']['WALCL'] == '2026-11-05T23:00:00+00:00'
    api().verify_macro_context(later, late)
    # Later collector/catalog changes do not replace frozen body as historical truth.
    (root/'manifest.json').write_text('{}', encoding='utf-8')
    catalog.write_text('later revision', encoding='utf-8')
    api().verify_macro_context(later, late)
    later['macro_liquidity']['metrics'][0]['value'] = '999'
    with pytest.raises(ValueError):
        api().verify_macro_context(later, late)


def test_macro_context_never_binds_future_event_rows(macro_files, tmp_path):
    root, catalog = macro_files
    at = datetime(2026, 11, 6, tzinfo=UTC)
    events = tmp_path/'events.json'
    events.write_text(json.dumps({'events': [{'family': 'cpi', 'event_key': 'future',
        'known_at': '2026-11-07T00:00:00+00:00', 'scheduled_at':
        '2026-11-08T00:00:00+00:00', 'source_url': 'https://www.bls.gov/'}]}), encoding='utf-8')
    result = api().freeze_macro_context(at, macro_root=root, catalog_path=catalog,
                                        events_path=events)
    assert result['event_catalog']['events'] == []


def test_invalid_optional_event_body_remains_an_explicit_gap(macro_files, tmp_path):
    root, catalog = macro_files
    events = tmp_path/'events.json'
    events.write_text('{"events":[null]}', encoding='utf-8')
    result = api().freeze_macro_context(datetime(2026, 11, 6, tzinfo=UTC),
        macro_root=root, catalog_path=catalog, events_path=events)
    assert result['event_catalog']['events'] == []
    assert 'event_material_invalid:AttributeError' in result['event_gaps']


@pytest.mark.parametrize('measurement', [None, [], {'cpi': None}])
def test_invalid_measurement_cannot_escape_optional_calendar_fallback(
    macro_files, tmp_path, measurement,
):
    import yaml
    from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import (
        load_catalog,
    )

    root, catalog = macro_files
    catalog.write_text(yaml.safe_dump({'schema_version': 'event-catalog.v1',
        'catalog': [next(row for row in load_catalog() if row.family == 'cpi').model_dump()]}),
        encoding='utf-8')
    events = tmp_path/'invalid-measurements.json'
    events.write_text(json.dumps({'events': [], 'measurements': measurement}), encoding='utf-8')
    at = datetime(2026, 11, 6, tzinfo=UTC)
    result = api().freeze_macro_context(at, macro_root=root,
        catalog_path=catalog, events_path=events)
    assert result['event_catalog']['events'] == []
    assert any(gap.startswith('event_material_invalid:') for gap in result['event_gaps'])
    api().verify_macro_context(result, at)


def test_default_event_index_is_frozen_and_sha_mismatch_stays_unknown(
    macro_files, tmp_path, monkeypatch,
):
    from packages.kernel.decision_hub_kernel.application import positioning_event_material as loader

    root, catalog = macro_files
    material = tmp_path/'default-events.json'
    material.write_text('{"events":[]}', encoding='utf-8')
    index = tmp_path/'event-index.json'
    digest = hashlib.sha256(material.read_bytes()).hexdigest()
    index.write_text(json.dumps({'schema_version': 'positioning-event-index.v1',
        'path': str(material), 'sha256': digest}), encoding='utf-8')
    read = loader.read_event_material
    monkeypatch.delenv('DECISION_HUB_POSITIONING_EVENTS', raising=False)
    monkeypatch.setattr(loader, 'read_event_material', lambda path=None: read(
        path, index_path=index))
    result = api().freeze_macro_context(datetime(2026, 11, 6, tzinfo=UTC),
        macro_root=root, catalog_path=catalog)
    assert result['event_sources']['events'] == {'path': str(material.resolve()), 'sha256': digest}
    material.write_text('{"events":[null]}', encoding='utf-8')
    changed = api().freeze_macro_context(datetime(2026, 11, 6, tzinfo=UTC),
        macro_root=root, catalog_path=catalog)
    assert 'event_material_unavailable:ValueError' in changed['event_gaps']
    assert changed['event_catalog']['events'] == []
