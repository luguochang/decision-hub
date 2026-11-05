import asyncio
from datetime import UTC, datetime, timedelta
import sqlite3
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from apps.hub_api.event_lifecycle_routes import event_lifecycle_router
from packages.contracts_py.decision_hub_contracts.models import SourceManifest
from packages.kernel.decision_hub_kernel.application.event_coverage import EventCoverageService
from packages.kernel.decision_hub_kernel.application.source_ingest import SourceIngestionService
from packages.kernel.decision_hub_kernel.persistence.db import Database, SourcePollAttemptRecord
from packages.kernel.decision_hub_kernel.persistence.event_scenario_records import EventScenarioJobRecord
from packages.kernel.decision_hub_kernel.ports.sources import SourcePollResult
from packages.source_adapters.registry import SourceRegistry
from .test_event_realization import FixtureArchive, SAVED


def test_real_calendar_allows_scheduled_release_slot_through_both_six_hour_gates(tmp_path):
    path = tmp_path / 'poll.sqlite3'
    db = Database('sqlite:///' + path.as_posix())
    db.create_all()
    with sqlite3.connect(path.as_uri(), uri=True) as connection:
        connection.execute('ATTACH DATABASE ? AS saved', ((SAVED / 'scenario-control-01.sqlite3').as_uri() + '?mode=ro',))
        for table in ('observations', 'source_poll_attempts', 'raw_captures'):
            connection.execute(f'INSERT INTO main.{table} SELECT * FROM saved.{table}')
        connection.commit()
    archive = FixtureArchive(tmp_path / 'raw')
    t0 = datetime(2026, 11, 10, 13, 30, tzinfo=UTC)
    clock = [t0 - timedelta(hours=2)]

    class Source:
        manifest = SourceManifest(source_id='bls-public-api', source_type='official_feed', version='fixture.v1', authority_level='official')
        calls = 0

        async def poll(self, cursor=None):
            self.calls += 1
            return SourcePollResult(source_id=self.manifest.source_id, cursor_before=cursor,
                cursor_after=cursor, envelopes=(), fetched_at=clock[0], next_poll_at=clock[0] + timedelta(hours=6))

    source = Source()
    registry = SourceRegistry()
    registry.register(source)
    ingestion = SourceIngestionService(db, registry, clock=lambda: clock[0], event_archive=archive)
    assert not asyncio.run(ingestion.poll_once('bls-public-api')).skipped
    clock[0] = t0 + timedelta(seconds=60)
    assert not asyncio.run(ingestion.poll_due('bls-public-api')).skipped
    assert source.calls == 2
    assert asyncio.run(ingestion.poll_due('bls-public-api')).skipped
    clock[0] = t0 + timedelta(seconds=300)
    assert asyncio.run(ingestion.poll_once('bls-public-api')).skipped
    assert not asyncio.run(ingestion.poll_due('bls-public-api')).skipped
    with db.session() as session:
        tags = session.scalars(select(SourcePollAttemptRecord.trigger_type).where(
            SourcePollAttemptRecord.source_id == 'bls-public-api',
            SourcePollAttemptRecord.started_at >= t0 - timedelta(hours=2),
            SourcePollAttemptRecord.status != 'skipped',
        ).order_by(SourcePollAttemptRecord.started_at)).all()
    assert source.calls == 3
    assert tags == ['manual', 'scheduled_cpi:2026-11-10:01', 'scheduled_cpi:2026-11-10:05']


def test_missing_event_inputs_create_visible_pre_event_notice_and_idempotent_ack(tmp_path):
    db = Database('sqlite:///' + (tmp_path / 'coverage.sqlite3').as_posix())
    db.create_all()
    at = datetime(2026, 11, 10, 12, tzinfo=UTC)
    t0 = at + timedelta(minutes=90)
    with db.session() as session:
        session.add(EventScenarioJobRecord(job_id='coverage-fixture', event_key='fred-cpi:2026-11-10',
            scheduled_at=t0, reference_period=None, slot_id='2026-11-10', job_kind='forecast', scope_key='global',
            input_hash='0' * 64, model_hash='1' * 64, input_manifest_json='{}', state='waiting_inputs',
            attempts=0, lease_generation=0, created_at=at, updated_at=at))
    service = EventCoverageService(db, clock=lambda: at)
    assert service.tick() == 3 and service.tick() == 3
    rows = service.for_event('fred-cpi:2026-11-10')
    assert [r['state'] for r in rows] == ['missing', 'missing', 'pending']
    assert rows[0]['forecast_id'] is None
    app = FastAPI()
    app.include_router(event_lifecycle_router(db, archive=FixtureArchive(tmp_path / 'raw'),
        require_owner=lambda value: value or 'owner', feature_root=tmp_path / 'features', clock=lambda: at))
    client = TestClient(app)
    view = client.get('/v1/event-lifecycles/fred-cpi:2026-11-10', headers={'X-Owner-Id': 'owner'}).json()
    assert view['realization']['state'] == 'awaiting_release' and len(view['notices']) == 2
    notice_id = view['notices'][0]['notice_id']
    body = {'request_id': 'same-ack', 'command': 'ack'}
    first = client.post(f'/v1/event-notices/{notice_id}/commands', headers={'X-Owner-Id': 'owner', 'Idempotency-Key': 'same-ack'}, json=body)
    assert first.status_code == 200
    assert client.post(f'/v1/event-notices/{notice_id}/commands', headers={'X-Owner-Id': 'owner', 'Idempotency-Key': 'same-ack'}, json=body).json() == first.json()
    view = client.get('/v1/event-lifecycles/fred-cpi:2026-11-10', headers={'X-Owner-Id': 'owner'}).json()
    assert view['notices'][0]['ack_at'] and view['notices'][0]['display_at'] is None


def _calendar_boundary_fixture() -> tuple[list[Any], dict[str, Any], dict[str, Any]]:
    from copy import deepcopy

    from packages.kernel.decision_hub_kernel.application.positioning_event_catalog import (
        CatalogEntry,
    )

    source = 'https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html'
    known = '2026-11-04T21:26:00.046140+00:00'
    event = dict(event_key='ecb:2026-10-29T13:45:00+00:00:press_conference', family='ecb',
                 phase='press_conference', time_precision='exact',
                 scheduled_at='2026-10-29T13:45:00+00:00', source_timezone='Europe/Berlin',
                 jurisdiction='EA', known_at=known, source_url=source)
    future = event | dict(event_key='fixture:ecb:policy_meeting', phase='policy_meeting',
                          time_precision='date', scheduled_at=None, scheduled_date='2026-12-16',
                          scheduled_end_date='2026-12-17', source_timezone=None)
    catalog = [CatalogEntry(family='ecb', title='ECB fixture', publisher='ECB', frequency='fixture',
                            beijing_time='核对原日期精度', requested_grade='S', source_url=source)]
    material = dict(events=[future, event], surprise_history=[], measurements={'ecb': dict(
        known_at=known, measured_grade='S', measured_vol_ratio=1.6, sample_count=12,
        average_btc_impact=0.01, coverage={'status': 'fixture_measurement'})})
    manifest = dict(schema_version='event-coverage.v1', known_at=known,
                    review_window={'start': '2026-10-29', 'end': '2026-12-31'},
                    required_events=[deepcopy(event)], review_domains=[dict(
                        domain='ecb', status='reviewed', source_url=source, checked_at=known,
                        expires_at='2026-11-11T21:26:00+00:00')])
    return catalog, material, manifest


@pytest.mark.parametrize(
    ('cutoff', 'expected_keys'),
    [
        ('2026-11-05T13:44:00+00:00', [
            'ecb:2026-10-29T13:45:00+00:00:press_conference', 'fixture:ecb:policy_meeting']),
        ('2026-11-05T13:45:00+00:00', [
            'ecb:2026-10-29T13:45:00+00:00:press_conference', 'fixture:ecb:policy_meeting']),
        ('2026-11-05T13:46:00+00:00', ['fixture:ecb:policy_meeting']),
    ],
)
def test_coverage_survives_event_card_seven_day_visibility_boundary(
    cutoff: str, expected_keys: list[str]
) -> None:
    from copy import deepcopy

    from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
        event_dashboard,
    )

    catalog, material, manifest = _calendar_boundary_fixture()
    original = deepcopy(material)
    result = event_dashboard(catalog, material, datetime.fromisoformat(cutoff), manifest)
    assert result['coverage_audit']['missing_event_keys'] == []
    assert result['coverage_audit']['status'] == 'verified'
    assert [row['event_key'] for row in result['events']] == expected_keys
    assert all(row['probabilities'] is None and row['source_url'] ==
               'https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html'
               for row in result['events'])
    assert all(row['grade'] == 'S' and row['volatility_context']['sample_count'] == 12
               for row in result['events'])
    assert material == original


@pytest.mark.parametrize(
    'mutation',
    [None, {'scheduled_at': '2026-10-29T14:45:00+00:00'}, {'phase': 'announcement'},
     {'known_at': '2026-11-06T00:00:00+00:00'}, {'source_url': 'http://example.test/unverified'},
     {'family': 'unregistered_fixture'}],
)
def test_coverage_still_rejects_missing_or_ineligible_hidden_event(
    mutation: dict[str, str] | None,
) -> None:
    from packages.kernel.decision_hub_kernel.application.positioning_event_cards import (
        event_dashboard,
    )

    catalog, material, manifest = _calendar_boundary_fixture()
    event = material['events'].pop()
    if mutation is not None:
        material['events'].append(event | mutation)
    result = event_dashboard(catalog, material, datetime(2026, 11, 5, 13, 46, tzinfo=UTC), manifest)
    assert result['coverage_audit']['missing_event_keys'] == [
        'ecb:2026-10-29T13:45:00+00:00:press_conference']
    assert result['coverage_audit']['status'] == 'incomplete'
