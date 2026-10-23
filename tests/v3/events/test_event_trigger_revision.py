"""稳定逻辑 ID 可以在派发前换日历版本；一旦 armed 就不能产生新付费代次。"""

from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.events.triggers import EventTriggerEngine
from tests.v3.events.test_event_trigger_support import DUE, Sink, policy
from tests.v3.events.test_events_support import environment, ingest
from tests.v3.feature_store.test_calendar_support import FED_HTML


def test_unarmed_reschedule_supersedes_payload_without_changing_request_id(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    engine = EventTriggerEngine(store, policy(spec), Sink())
    old = engine.plan_due(DUE)[0]
    later = DUE + timedelta(hours=1)
    changed = FED_HTML.replace(b"<p>28</p>", b"<p>29</p>")
    ingest(artifacts, store, spec, later, changed)
    assert engine.plan_due(later + timedelta(seconds=1)) == ()
    assert engine.history(old.trigger_id)[-1].state.status == "superseded"
    new_due = DUE + timedelta(days=1)
    ingest(artifacts, store, spec, new_due - timedelta(minutes=1), changed)
    new = engine.plan_due(new_due)[0]
    assert new.request_id == old.request_id and new.trigger_id == old.trigger_id
    assert new.generation == 2 and new.input_sha256 != old.input_sha256


async def test_armed_old_generation_cannot_be_hidden_by_new_calendar_revision(
    tmp_path: Path,
) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    sink = Sink(lose_ack=True, accepted=False)
    engine = EventTriggerEngine(store, policy(spec), sink)
    old = engine.plan_due(DUE)[0]
    with pytest.raises(TimeoutError):
        await engine.dispatch(old.trigger_id, DUE)
    new_due = DUE + timedelta(days=1)
    changed = FED_HTML.replace(b"<p>28</p>", b"<p>29</p>")
    ingest(artifacts, store, spec, new_due - timedelta(minutes=1), changed)
    assert engine.plan_due(new_due) == ()
    await engine.dispatch(old.trigger_id, new_due)
    assert len(sink.posts) == 1
    assert engine.history(old.trigger_id)[-1].intent.generation == 1


def test_late_24h_tick_is_recorded_skipped_without_grace(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    now = DUE + timedelta(hours=24, microseconds=1)
    ingest(artifacts, store, spec, now - timedelta(seconds=1))
    engine = EventTriggerEngine(store, policy(spec, 24), Sink())
    assert engine.plan_due(now) == ()
    states = engine.all_history()
    assert any(record.state.status == "skipped_late" for record in states)


async def test_armed_restore_uses_pinned_observation_not_later_imported_past_row(
    tmp_path: Path,
) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    sink = Sink(lose_ack=True)
    engine = EventTriggerEngine(store, policy(spec), sink)
    intent = engine.plan_due(DUE)[0]
    with pytest.raises(TimeoutError):
        await engine.dispatch(intent.trigger_id, DUE)
    ingest(artifacts, store, spec, DUE - timedelta(seconds=30))
    result = await engine.dispatch(intent.trigger_id, DUE + timedelta(seconds=1))
    assert result.state.status == "acknowledged" and len(sink.posts) == 1


def test_explicit_cancellation_invalidates_unarmed_intent(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    engine = EventTriggerEngine(store, policy(spec), Sink())
    intent = engine.plan_due(DUE)[0]
    changed = FED_HTML.replace(b"<p>FOMC Meeting</p>", b"<p>FOMC Meeting (Cancelled)</p>")
    changed = changed.replace(b"2:00 p.m.", b"")
    ingest(artifacts, store, spec, DUE + timedelta(seconds=1), changed)
    assert engine.plan_due(DUE + timedelta(seconds=2)) == ()
    assert engine.history(intent.trigger_id)[-1].state.status == "cancelled"
