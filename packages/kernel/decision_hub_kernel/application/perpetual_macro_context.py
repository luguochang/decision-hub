"""Optional local macro and event material, frozen once at admission cutoff."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packages.provider_adapters.macro_market.macro_history import (
    DEFAULT_DATA_ROOT,
    read_macro_history,
)

from ..ports.market_path import aware_utc, canonical_hash
from . import positioning_event_material
from .macro_liquidity import macro_liquidity_dashboard
from .positioning_event_cards import event_dashboard, validate_event_title
from .positioning_event_catalog import CATALOG_PATH, load_catalog
from .positioning_event_coverage import COVERAGE_PATH
from .positioning_event_timing import timing_fields, validate_stage_relations


def _identity(path: Path) -> dict[str, str]:
    return dict(path=str(path.resolve()), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def _slot(values: list[str], value: str | None) -> int | None:
    if value is None:
        return None
    if value not in values:
        values.append(value)
    return values.index(value)


def _catalog_table(dashboard: dict[str, Any], material: dict[str, Any], cutoff: datetime,
                   clocks: list[str], sources: list[str]) -> tuple[list[str], list[list[Any]]]:
    rows = []
    for original in dashboard['catalog']:
        row = dict(original)
        row['source_url_index'] = _slot(sources, row.pop('source_url'))
        known = material.get('measurements', {}).get(row['family'], {}).get('known_at')
        if known is not None and aware_utc(datetime.fromisoformat(known)) > cutoff:
            known = None
        row['measurement_known_at_index'] = _slot(clocks, known)
        rows.append(row)
    columns = list(rows[0]) if rows else []
    return columns, [[row[key] for key in columns] for row in rows]


def _research_calendar(dashboard: dict[str, Any], material: dict[str, Any],
                       cutoff: datetime) -> dict[str, Any]:
    clocks: list[str] = []
    sources: list[str] = []
    guidance: list[str] = []
    rows, expectations, scenarios = [], [], []
    titles = {row['family']: row['title'] for row in dashboard['catalog']}
    event_titles = {row['event_key']: row['title'] for row in dashboard['events']
                    if row['title'] != titles[row['family']]}
    for event in dashboard['events']:
        # Family measurements live once in catalog; absent direction estimates stay explicit.
        gaps = [gap for gap in event['gaps'] if gap not in (
            'insufficient_sample', 'volatility_measurement_insufficient', 'expected_unknown')]
        rows.append([event[key] for key in ('event_key', 'family', 'phase', 'scheduled_at')] + [
            _slot(clocks, event['known_at']), _slot(sources, event['source_url']),
            _slot(guidance, event['protective_guidance']), gaps] + [event.get(key) for key in (
                'time_precision', 'scheduled_date', 'source_timezone', 'jurisdiction',
                'window_start_at', 'window_end_at', 'card_state', 'scheduled_end_date',
                'timing_detail')])
        if event['consensus_status'] != 'expected_unknown':
            expectations.append({key: event[key] for key in (
                'event_key', 'consensus_status', 'consensus_value',
                'consensus_source_url', 'consensus_known_at')})
        conditional = [{key: value for key, value in item.items() if key != 'action'}
            for item in event['scenarios']
            if item['probabilities'] is not None or item['sample_count']]
        if conditional:
            scenarios.append(dict(event_key=event['event_key'], scenarios=conditional))
    columns, catalog = _catalog_table(dashboard, material, cutoff, clocks, sources)
    return dict(schema_version='perpetual-research-event-calendar.v1', as_of=dashboard['as_of'],
        events_columns=['event_key', 'family', 'phase', 'scheduled_at', 'known_at_index',
                        'source_url_index', 'guidance_index', 'gaps', 'time_precision',
                        'scheduled_date', 'source_timezone', 'jurisdiction', 'window_start_at',
                        'window_end_at', 'card_state', 'scheduled_end_date', 'timing_detail'],
        events=rows, **({'event_titles': event_titles} if event_titles else {}),
        catalog_columns=columns, catalog=catalog, known_at=clocks, source_urls=sources,
        protective_guidance=guidance, uncovered_families=dashboard['uncovered_families'],
        coverage_audit=dashboard.get('coverage_audit'),
        expectations=expectations, expectation_default='expected_unknown',
        conditional_scenarios=scenarios,
        conditional_scenario_default='unavailable_insufficient_sample_or_expectation',
        measurement_lookup='catalog contains family context; phase_measurement_unavailable '
                           'means no measurement for that phase, not inherited family evidence',
        table_encoding='Zip each row with its named columns; *_index resolves the named shared '
                       'table (known_at_index/measurement_known_at_index -> known_at; '
                       'source_url_index -> source_urls; guidance_index -> '
                       'protective_guidance). Null measurement time means unknown.')


def _event_times(calendar: dict[str, Any]) -> list[str]:
    audit = calendar.get('coverage_audit') or {}
    clocks = [audit['manifest_as_of']] if audit.get('manifest_as_of') else []
    if calendar['schema_version'] == 'perpetual-research-event-calendar.v1':
        return [*clocks, *calendar['known_at'], *(row['consensus_known_at']
                for row in calendar['expectations'])]
    return [*clocks, *(row['known_at'] for row in calendar['events'])]


def _calendar_titles_valid(calendar: dict[str, Any]) -> bool:
    if 'event_titles' not in calendar:
        return True
    titles = calendar['event_titles']
    if not isinstance(titles, dict):
        return False
    try:
        if calendar['schema_version'] == 'perpetual-research-event-calendar.v1':
            rows = [dict(zip(calendar['events_columns'], row, strict=True))
                    for row in calendar['events']]
        else:
            rows = calendar['events']
        keys = {row['event_key'] for row in rows}
        for key, title in titles.items():
            if not isinstance(key, str) or key not in keys:
                return False
            validate_event_title(title)
    except (ValueError, TypeError, KeyError):
        return False
    return True


def _calendar_timing_valid(calendar: dict[str, Any]) -> bool:
    if calendar['schema_version'] == 'perpetual-research-event-calendar.v1':
        if 'time_precision' not in calendar.get('events_columns', []):
            return not any(key in calendar.get('events_columns', [])
                           for key in ('scheduled_end_date', 'timing_detail'))
        rows = [dict(zip(calendar['events_columns'], row, strict=True))
                for row in calendar['events']]
    else:
        rows = calendar['events']
    try:
        if calendar['schema_version'] == 'perpetual-research-event-calendar.v1':
            for row in rows:
                row['known_at'] = calendar['known_at'][row['known_at_index']]
                row['source_url'] = calendar['source_urls'][row['source_url_index']]
        for row in rows:
            timing_fields(row)
        validate_stage_relations(rows)
    except (ValueError, TypeError, KeyError, IndexError):
        return False
    return True


def _macro(root: Path, cutoff: datetime) -> dict[str, Any]:
    history, gaps = read_macro_history(root)
    known, identity = {}, None
    try:
        path = root / 'manifest.json'
        raw = path.read_bytes()
        manifest = json.loads(raw)
        identity = dict(path=str(path.resolve()), sha256=hashlib.sha256(raw).hexdigest())
        for series in list(history):
            at = manifest['series'][series].get('downloaded_at')
            if at is None or aware_utc(datetime.fromisoformat(at)) > cutoff:
                history.pop(series)
                gaps[series] = 'macro_source_not_known_at_cutoff'
            else:
                known[series] = at
    except (OSError, ValueError, KeyError, TypeError):
        history = {}
        gaps['manifest'] = 'macro_manifest_unavailable'
    return dict(macro_liquidity=macro_liquidity_dashboard(history, cutoff), gaps=gaps,
                series_known_at=known, macro_source=identity)


def _events(cutoff: datetime, catalog_path: Path, events_path: Path | None) -> dict[str, Any]:
    catalog, material, identities, gaps = [], {}, {}, []
    try:
        # The catalog has no observation clock; its captured local publication is explicit.
        known = datetime.fromtimestamp(catalog_path.stat().st_mtime, UTC)
        if known > cutoff:
            raise ValueError('event_catalog_not_known_at_cutoff')
        catalog = load_catalog(catalog_path)
        identities['catalog'] = _identity(catalog_path) | dict(known_at=known.isoformat())
    except (OSError, ValueError, KeyError, TypeError) as error:
        gaps.append('event_catalog_unavailable:'+type(error).__name__)
    try:
        material, path = positioning_event_material.read_event_material(events_path)
        if path is not None:
            identities['events'] = _identity(path)
    except (OSError, ValueError, KeyError, TypeError) as error:
        gaps.append('event_material_unavailable:'+type(error).__name__)
    try:
        manifest = positioning_event_material.read_event_coverage_manifest(material)
        dashboard = event_dashboard(catalog, material, cutoff, coverage_manifest=manifest)
        if dashboard['coverage_audit']['manifest_as_of'] is not None:
            pointer = material.get('coverage_manifest') or {}
            manifest_path = Path(pointer.get('path', str(COVERAGE_PATH)))
            identities['coverage'] = _identity(manifest_path) | dict(
                known_at=dashboard['coverage_audit']['manifest_as_of'])
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        gaps.append('event_material_invalid:'+type(error).__name__)
        material = {}
        dashboard = event_dashboard(catalog, {}, cutoff, coverage_manifest={})
    return dict(event_catalog=_research_calendar(dashboard, material, cutoff),
                event_sources=identities, event_gaps=gaps)


def freeze_macro_context(cutoff: datetime, *, macro_root: Path | None = None,
                         catalog_path: Path = CATALOG_PATH,
                         events_path: Path | None = None) -> dict[str, Any]:
    """Read existing files only; current revised data is never a historical vintage."""
    cutoff = aware_utc(cutoff)
    root = macro_root or Path(os.getenv('DECISION_HUB_MACRO_ROOT', str(DEFAULT_DATA_ROOT)))
    body: dict[str, Any] = dict(schema_version='perpetual-macro-context.v1',
        as_of=cutoff.isoformat(),
        **_macro(root, cutoff), **_events(cutoff, catalog_path, events_path))
    body['status'] = 'available' if any(
        metric['value'] is not None for metric in body['macro_liquidity']['metrics']
    ) else 'unavailable'
    body['material_sha256'] = canonical_hash(body)
    return body


def verify_macro_context(original: dict[str, Any], cutoff: datetime) -> None:
    """The admission retains the complete small body; mutable catalogs are not reread."""
    body = {key: value for key, value in original.items() if key != 'material_sha256'}
    # The body fixes preparation time; later admission is only its upper bound.
    prepared = aware_utc(datetime.fromisoformat(body['as_of']))
    if (canonical_hash(body) != original['material_sha256']
        or not _calendar_titles_valid(body['event_catalog'])
        or not _calendar_timing_valid(body['event_catalog'])
        or prepared > aware_utc(cutoff)
        or aware_utc(datetime.fromisoformat(body['macro_liquidity']['as_of'])) != prepared
        or any(aware_utc(datetime.fromisoformat(at)) > prepared
               for at in body['series_known_at'].values())
        or any(aware_utc(datetime.fromisoformat(at)) > prepared
               for at in _event_times(body['event_catalog']))
        or any(row.get('known_at') is not None and aware_utc(datetime.fromisoformat(
            row['known_at'])) > prepared for row in body.get('event_sources', {}).values())
        or any(row['available_at'] is not None and aware_utc(datetime.fromisoformat(
            row['available_at'])) > prepared for row in body['macro_liquidity']['metrics'])):
        raise ValueError('perpetual_macro_context_original_changed')
