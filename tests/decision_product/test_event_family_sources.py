"""Real official bytes replayed offline through poll, admission, archive and agenda.

Snapshots were fetched 2026-10-23; a replay is not historical PIT proof or a
numerical actual/consensus source. HTTP and the replay clock are controlled.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from packages.kernel.decision_hub_kernel.application.admission import AdmissionService
from packages.kernel.decision_hub_kernel.application.official_schedule_original import (
    read_official_schedule_original_in_session,
)
from packages.kernel.decision_hub_kernel.application.perpetual_event_agenda import (
    collect_event_agenda_in_session,
    read_event_agenda_in_session,
)
from packages.kernel.decision_hub_kernel.persistence.db import (
    ObservationRecord,
    RawCaptureRecord,
    SourcePollAttemptRecord,
)
from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash
from packages.source_adapters.official_feeds.presets import official_source_presets
from tests.decision_product.test_okx_perpetual_original import (
    persisted_original as persisted_original,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "sources"
REPLAY_AT = datetime(2026, 10, 23, 1, 48, tzinfo=UTC)


class _ClockType(type):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class _ReplayClock(datetime, metaclass=_ClockType):
    @classmethod
    def now(cls, tz=None):
        return REPLAY_AT.astimezone(tz) if tz else REPLAY_AT.replace(tzinfo=None)


def poll_original(db, archive, source_id, filename):
    raw = (FIXTURES / filename).read_bytes()

    async def ics_fetcher(_url):
        return 200, raw

    async def html_fetcher(_url):
        return 200, raw.decode("utf8")

    source = next(
        (s for s in official_source_presets(
            calendar_fetcher=ics_fetcher, html_calendar_fetcher=html_fetcher
        ) if s.manifest.source_id == source_id),
        None,
    )
    assert source is not None, f"official schedule not installed: {source_id}"
    with (
        patch("packages.source_adapters.official_feeds.calendar.datetime", _ReplayClock),
        patch("packages.source_adapters.official_feeds.html_calendar.datetime", _ReplayClock),
    ):
        result = asyncio.run(source.poll())
    at = result.fetched_at
    attempt_id = "replay_" + source_id
    digest, ref = archive.put(raw)
    with db.session() as session:
        session.add(RawCaptureRecord(
            capture_id=attempt_id, context_id="source:" + attempt_id,
            url=source.endpoint, status_code=200, body_hash=digest, body_ref=ref,
            byte_count=len(raw), media_type="text/plain",
            adapter_version=source.manifest.version, error_code=None,
            started_at=at - timedelta(seconds=2), completed_at=at - timedelta(seconds=1),
            recorded_at=at - timedelta(microseconds=1),
        ))
        session.add(SourcePollAttemptRecord(
            attempt_id=attempt_id, source_id=source_id, trigger_type="manual",
            status="succeeded", started_at=at - timedelta(seconds=3),
            completed_at=at + timedelta(seconds=1), cursor_before=None,
            cursor_after=result.cursor_after, received_count=len(result.envelopes),
            accepted_count=len(result.envelopes), duplicate_count=0, revision_count=0,
            latency_ms=1, error_code=None,
            content_snapshot_json=result.content_snapshot.model_dump_json(),
        ))
    AdmissionService(db, clock=lambda: at + timedelta(milliseconds=1)).admit_envelopes(
        result.envelopes
    )
    return result, at + timedelta(seconds=2)


def test_bea_personal_income_schedule_reaches_agenda_with_no_invented_actual(persisted_original):
    db, archive, instrument_source, capture = persisted_original
    result, cutoff = poll_original(db, archive, "bea-calendar", "bea-schedule-20261023.ics")
    # GDP and state/county income releases also contain "personal income";
    # they must never become this national monthly PCE release family.
    assert result.envelopes
    assert all(e.raw_text.startswith("Personal Income and Outlays,") for e in result.envelopes)
    assert all(e.macro_event.actual_value is None for e in result.envelopes)
    with db.session() as session:
        agenda = collect_event_agenda_in_session(
            session, archive=archive, as_of=cutoff,
            instrument_refs=[instrument_source.metadata_contract_reference(capture.capture_id)],
            window_end=datetime(2026, 10, 30, tzinfo=UTC),
        )
        pce = [e for e in agenda.entries if e.family == "pce"]
        assert len(pce) == 1
        assert pce[0].stage_id == "release"
        assert pce[0].scheduled_at == datetime(2026, 10, 29, 12, 30, tzinfo=UTC)
        assert pce[0].time_precision == "exact"
        assert pce[0].dependency_status == "unknown"
        coverage = next(c for c in agenda.coverage if c.family == "pce")
        assert coverage.status == "available"
        assert "pce_actual_prior_consensus_and_family_scenario_not_bound" in coverage.reason_codes
        assert read_event_agenda_in_session(session, agenda, archive=archive) == agenda


def test_fed_current_official_bytes_reopen_at_date_precision(persisted_original):
    db, archive, instrument_source, capture = persisted_original
    _, cutoff = poll_original(db, archive, "fed-calendar", "fed-calendar-20261023.html")
    with db.session() as session:
        observations = session.query(ObservationRecord).filter_by(source_id="fed-calendar").all()
        assert observations
        for row in observations:
            original = read_official_schedule_original_in_session(
                session, row.observation_id, archive=archive, cutoff_at=cutoff
            )
            assert original.time_precision == "date" and original.scheduled_at is None
        agenda = collect_event_agenda_in_session(
            session, archive=archive, as_of=cutoff,
            instrument_refs=[instrument_source.metadata_contract_reference(capture.capture_id)],
            window_end=datetime(2026, 10, 29, tzinfo=UTC),
        )
        fed = [e for e in agenda.entries if e.family == "fomc"]
        assert len(fed) == 1 and fed[0].scheduled_date.isoformat() == "2026-10-28"
        assert fed[0].scheduled_at is None and fed[0].stage_id == "meeting_date"
        assert next(c for c in agenda.coverage if c.family == "fomc").status == "date_only"
        assert read_event_agenda_in_session(session, agenda, archive=archive) == agenda


def test_bea_absent_event_in_current_72h_is_covered_no_upcoming(persisted_original):
    db, archive, instrument_source, capture = persisted_original
    _, cutoff = poll_original(db, archive, "bea-calendar", "bea-schedule-20261023.ics")
    with db.session() as session:
        agenda = collect_event_agenda_in_session(
            session, archive=archive, as_of=cutoff,
            instrument_refs=[instrument_source.metadata_contract_reference(capture.capture_id)],
            window_end=cutoff + timedelta(hours=72),
        )
        assert not [e for e in agenda.entries if e.family == "pce"]
        assert next(c for c in agenda.coverage if c.family == "pce").status == "no_upcoming"


def test_bea_changed_archived_bytes_are_rejected(persisted_original):
    db, archive, instrument_source, capture = persisted_original
    poll_original(db, archive, "bea-calendar", "bea-schedule-20261023.ics")
    with db.session() as session:
        row = session.query(ObservationRecord).filter_by(source_id="bea-calendar").first()
        raw_capture = session.get(RawCaptureRecord, "replay_bea-calendar")
        path = archive.root / raw_capture.body_hash[:2] / raw_capture.body_hash
        path.write_bytes(path.read_bytes() + b" ")
        with pytest.raises(ValueError, match="archive"):
            read_official_schedule_original_in_session(
                session, row.observation_id, archive=archive,
                cutoff_at=datetime.now(UTC) + timedelta(minutes=1),
            )


def test_old_agenda_without_bea_provider_still_reopens(persisted_original):
    """Saved pre-adapter unavailable coverage retains its original wire shape."""
    db, archive, instrument_source, capture = persisted_original
    cutoff = datetime(2026, 10, 18, 12, tzinfo=UTC)
    with db.session() as session:
        agenda = collect_event_agenda_in_session(
            session, archive=archive, as_of=cutoff,
            instrument_refs=[instrument_source.metadata_contract_reference(capture.capture_id)],
            window_end=cutoff + timedelta(hours=72),
        ).model_dump(mode="json")
        agenda["coverage"][-1] = dict(
            family="pce", source_id=None, status="unavailable",
            reason_codes=["pce_future_schedule_provider_unavailable"],
            coverage_ref=None, known_at=None, original_json=None,
        )
        agenda["payload_hash"] = canonical_hash(
            {key: value for key, value in agenda.items() if key != "payload_hash"}
        )
        assert read_event_agenda_in_session(session, agenda, archive=archive).model_dump(
            mode="json"
        ) == agenda


def test_bea_date_without_time_remains_date_precision():
    source = next(s for s in official_source_presets() if s.manifest.source_id == "bea-calendar")
    # Explicitly synthetic source-shape counterexample, not the official snapshot.
    raw = (
        b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:date-only\r\n"
        b"SUMMARY:Personal Income and Outlays, September 2026\r\n"
        b"DTSTART;VALUE=DATE:20261029\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    event = source._parse_events(raw, datetime(2026, 10, 23, tzinfo=UTC))[0]
    assert event.macro_event.time_precision == "date"
    assert event.macro_event.scheduled_date.isoformat() == "2026-10-29"
    assert event.macro_event.scheduled_at.hour == 0
    assert "time not announced" in event.raw_text
