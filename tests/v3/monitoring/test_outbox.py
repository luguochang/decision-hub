from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.request_queue import RequestStore

from .test_checks import NOW, assessment, environment


def triggered(tmp_path: Path) -> MonitorStore:
    store, monitor_id, refs = environment(tmp_path)
    store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW + timedelta(minutes=1),
        evaluation=assessment(refs),
    )
    return store


def test_followup_ack_cannot_precede_actual_enqueue_and_recovery_reuses_id(tmp_path: Path) -> None:
    store = triggered(tmp_path)
    store.clock = lambda: NOW + timedelta(minutes=3)
    action = next(item for item in store.pending_actions() if item.kind == "followup")
    owner, recovered = str(uuid4()), str(uuid4())
    store.append_action_event(action.action_id, expected_seq=0, state="armed", owner=owner)
    with pytest.raises(CoreError):
        store.append_action_event(
            action.action_id, expected_seq=1, state="acknowledged", owner=owner
        )
    requests = RequestStore(store.db_path)
    assert action.request_id is not None
    first, created = requests.enqueue(action.request_id, action.symbol, action.horizon)
    assert created
    store.append_action_event(
        action.action_id,
        expected_seq=1,
        state="armed",
        owner=recovered,
        reason="recovered_followup",
    )
    again, created = requests.enqueue(action.request_id, action.symbol, action.horizon)
    assert first == again and created is False
    with pytest.raises(CoreError):
        store.append_action_event(
            action.action_id, expected_seq=2, state="acknowledged", owner=owner
        )
    saved = store.append_action_event(
        action.action_id, expected_seq=2, state="acknowledged", owner=recovered
    )
    assert saved.state == "acknowledged" and len(store.action_events(action.action_id)) == 4


def test_armed_notification_cannot_be_reclaimed_or_unknown_auto_resent(tmp_path: Path) -> None:
    store = triggered(tmp_path)
    store.clock = lambda: NOW + timedelta(minutes=3)
    action = next(item for item in store.pending_actions() if item.kind == "notification")
    owner = str(uuid4())
    store.append_action_event(action.action_id, expected_seq=0, state="armed", owner=owner)
    with pytest.raises(CoreError):
        store.append_action_event(
            action.action_id, expected_seq=1, state="armed", owner=str(uuid4())
        )
    store.append_action_event(
        action.action_id, expected_seq=1, state="unknown", owner=owner, reason="ack_unknown"
    )
    with pytest.raises(CoreError):
        store.append_action_event(action.action_id, expected_seq=2, state="armed", owner=owner)
    assert all(item.action_id != action.action_id for item in store.pending_actions())


def test_action_clock_cannot_regress_before_persisted_trigger(tmp_path: Path) -> None:
    store = triggered(tmp_path)
    store.clock = lambda: NOW
    action = store.pending_actions()[0]
    with pytest.raises(CoreError):
        store.append_action_event(
            action.action_id, expected_seq=0, state="armed", owner=str(uuid4())
        )
